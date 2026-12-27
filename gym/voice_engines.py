"""Compare engines for speech on the clips of gym/voice_say.py.

    .venv/bin/python gym/voice_engines.py right MODELS CLIPS ENGINE... [--in quiet,talk] [--lang told|auto] [--words]
    .venv/bin/python gym/voice_engines.py live MODELS CLIPS ENGINE... [--tries 3]

"right" counts what is understood, as fast as the engine can. "live" hands
the sound over in real time, as a microphone would, and measures when words
appear and how long after the last sound the final text is there. Engines take
turns, so that a busy moment of the PC does not hit only one of them.

Somebody works on this PC meanwhile: gym/voice_calm.py keeps every run to 3
threads at the lowest priority, and only one engine works at a time.
"""
import argparse
import json
import os
import re
import resource
import sys
import threading
import time
import unicodedata
import wave

from voice_calm import THREADS  # before numpy: it sets the thread counts

import numpy as np

RATE = 16000


def sound(path):
    with wave.open(path) as f:
        return np.frombuffer(f.readframes(f.getnframes()),
                             "<i2").astype(np.float32) / 32768


# ---- engines: whole(x) for a sentence; start/feed/finish while speaking ----

class Transcribe:
    """A model file for transcribe.cpp. stream: options for its own streaming
    mode; None: the growing sound is read again and again."""
    file = None
    stream_options = None
    backend = "cpu"

    def __init__(self, models):
        import transcribe_cpp
        transcribe_cpp.set_log_callback(lambda level, text: None)
        self.t = transcribe_cpp
        self.model = transcribe_cpp.Model(
            os.path.join(models, "transcribe", self.file),
            backend=self.backend)
        self.session = self.model.session(n_threads=THREADS)
        self.stream = None
        self.boosts = self.model.supports("vocabulary")

    def language(self, lang):
        return lang

    def options(self, lang, words):
        more = {"vocabulary": list(words)} if words and self.boosts else {}
        return dict(more, language=self.language(lang))

    def whole(self, x, lang=None, words=()):
        return self.session.run(x, **self.options(lang, words)).text

    def start(self, lang=None, words=()):
        if self.stream is not None:
            self.stream.reset()
        self.stream = self.session.stream(
            family=self.stream_options(self.t), **self.options(lang, words))

    def cancel(self):
        """End a running whole(): it raises Aborted."""
        self.session.cancel()

    def feed(self, x):
        if self.stream.feed(x).result_changed:
            return self.stream.text().display

    def finish(self):
        self.stream.finalize()
        return self.stream.text().display


class Unified(Transcribe):
    file = "nemotron-labs-unified-asr-0.6b-Q4_K_M.gguf"


class UnifiedStream(Unified):
    @staticmethod
    def stream_options(t):
        return t.ParakeetBufferedStreamOptions(left_ms=5600, chunk_ms=160,
                                               right_ms=400)


class UnifiedStreamShort(Unified):
    @staticmethod
    def stream_options(t):
        return t.ParakeetBufferedStreamOptions(left_ms=2800, chunk_ms=160,
                                               right_ms=160)


class Nemotron(Transcribe):
    file = "nemotron-3.5-asr-streaming-0.6b-Q4_K_M.gguf"
    right = 3

    def language(self, lang):
        return {"en": "en-US", "es": "es-ES", "pt": "pt-BR"}.get(lang)

    def stream_options(self, t):
        return t.ParakeetStreamOptions(att_context_right=self.right)


class NemotronFast(Nemotron):
    right = 1


class Cohere(Transcribe):
    file = "cohere-transcribe-2.0-nano-Q4_K_M.gguf"


class Whisper(Transcribe):
    file = "whisper-small-Q4_K_M.gguf"


class UnifiedGPU(Unified):
    backend = "vulkan"


class CohereGPU(Cohere):
    backend = "vulkan"


class WhisperGPU(Whisper):
    backend = "vulkan"


class NemotronGPU(Nemotron):
    backend = "vulkan"


class Tiny:
    """TinyASR: the pack that holds all three languages."""

    def __init__(self, models):
        import tinyasr
        self.t = tinyasr
        self.model = tinyasr.Model(
            os.path.join(models, "tinyasr", "en-es-it-pt.tzf.gz"),
            vad=os.path.join(models, "tinyasr", "silero_vad.onnx.gz"),
            offline=True, threads=THREADS)

    def start(self, lang=None, words=()):
        self.stream = self.model.stream(language=lang or ["en", "es", "pt"])
        self.done, self.draft = [], []

    def text(self):
        return "".join((" " if i and not w.join else "") + w.text
                       for i, w in enumerate(self.done + self.draft))

    def take(self, events):
        for e in events:
            if isinstance(e, self.t.Commit):
                self.done += e.words
                self.draft = []
            elif isinstance(e, self.t.Partial):
                self.draft = list(e.open + e.tail)
        return self.text() if events else None

    def feed(self, x):
        return self.take(self.stream.push(
            (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()))

    def finish(self):
        self.take(self.stream.finish())
        return self.text()


class Vosk:
    """One small model per language; without a language all three listen and
    the surest one is taken."""

    def __init__(self, models):
        import vosk
        vosk.SetLogLevel(-1)
        self.v = vosk
        folder = os.path.join(models, "vosk")
        self.models = {n.split("-")[3][:2]: vosk.Model(os.path.join(folder, n))
                       for n in sorted(os.listdir(folder))
                       if os.path.isdir(os.path.join(folder, n))}

    def start(self, lang=None, words=()):
        self.ears = [self.v.KaldiRecognizer(self.models[k], RATE)
                     for k in ([lang] if lang else self.models)]
        self.said = [[] for _ in self.ears]
        for e in self.ears:
            e.SetWords(True)

    def feed(self, x):
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        for e, said in zip(self.ears, self.said):
            if e.AcceptWaveform(pcm):
                said += json.loads(e.Result()).get("result", [])
        return " ".join([w["word"] for w in self.said[0]] + [json.loads(
            self.ears[0].PartialResult())["partial"]]).strip()

    def finish(self):
        for e, said in zip(self.ears, self.said):
            said += json.loads(e.FinalResult()).get("result", [])
        best = max(self.said, key=lambda s: sum(w["conf"] * (
            w["end"] - w["start"]) for w in s) if s else 0)
        return " ".join(w["word"] for w in best)


ENGINES = {
    "unified": Unified, "unified-stream": UnifiedStream,
    "unified-stream-short": UnifiedStreamShort, "nemotron": Nemotron,
    "nemotron-fast": NemotronFast, "cohere": Cohere, "whisper": Whisper,
    "tiny": Tiny, "vosk": Vosk, "unified-gpu": UnifiedGPU,
    "cohere-gpu": CohereGPU, "whisper-gpu": WhisperGPU,
    "nemotron-gpu": NemotronGPU}


def streams(engine):
    return getattr(engine, "stream_options", True) is not None


# ---- marking --------------------------------------------------------------

NUMBERS = {"three": "3", "tres": "3", "ten": "10", "diez": "10", "dez": "10",
           "thirty": "30", "treinta": "30", "trinta": "30"}
PERCENT = {"en": " percent", "es": " por ciento", "pt": " por cento"}


def plain(text, lang="en"):
    text = text.lower().replace("%", PERCENT[lang]).replace("’", "'")
    text = "".join(c for c in unicodedata.normalize("NFD", text)
                   if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^\w' ]+", " ", text)
    return " ".join(NUMBERS.get(w, w) for w in text.split())


def understood(text, must, lang):
    at, text = 0, " %s " % plain(text, lang)
    for choice in must.split(","):
        found = [m for m in (re.compile(
            r"(?<=\W)%s(?=\W)" % re.escape(plain(c, lang))).search(text, at)
            for c in choice.split("|")) if m]
        if not found:
            return False
        at = min(m.end() for m in found)
    return True


def errors(said, heard):
    """(wrong words, words)"""
    a, b = said.split(), heard.split()
    row = list(range(len(b) + 1))
    for i, w in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, v in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1,
                                       last + (w != v))
    return row[-1], len(a)


def named(text, name):
    squeezed = plain(text).replace(" ", "")
    return plain(name).replace(" ", "") in squeezed


# ---- the two comparisons ---------------------------------------------------

def right(engines, clips, folder, told, words, out):
    marks = []
    for name, load in engines.items():
        engine, table = load(), {}  # one at a time: the last one is let go
        for c in clips:
            x = sound(os.path.join(folder, c["file"]))
            lang = c["lang"] if told else None
            t = time.monotonic()
            if streams(engine):
                engine.start(lang, words)
                for a in range(0, len(x), 2560):
                    engine.feed(x[a:a + 2560])
                text = engine.finish()
            else:
                text = engine.whole(x, lang, words)
            took = time.monotonic() - t
            wrong, of = errors(plain(c["text"], c["lang"]),
                               plain(text, c["lang"]))
            if c["condition"] == "names":
                ok = named(text, c["must"])
            elif c["must"]:
                ok = understood(text, c["must"], c["lang"])
            else:  # recordings of people: nobody chose the words that count
                ok = not wrong
            marks.append(dict(c, engine=name, heard=text, ok=ok, wrong=wrong,
                              of=of, took=round(took, 3)))
            cell = table.setdefault((c["condition"], c["lang"]), [0, 0, 0, 0])
            for i, v in enumerate((ok, 1, wrong, of)):
                cell[i] += v
        print("\n%s (%s, %s)" % (name, "language told" if told else
                                 "language not told", "names given" if words
                                 else "no names given"))
        for condition in dict.fromkeys(k[0] for k in table):
            row = [table[k] for k in table if k[0] == condition]
            print("  %-7s understood %3d/%3d  wrong words %4.1f%%   %s" % (
                condition, sum(r[0] for r in row), sum(r[1] for r in row),
                100 * sum(r[2] for r in row) / sum(r[3] for r in row),
                "  ".join("%s %d/%d" % (k[1], table[k][0], table[k][1])
                          for k in table if k[0] == condition)), flush=True)
    if out:
        with open(out, "a", encoding="utf-8") as f:
            for m in marks:
                f.write(json.dumps(dict(m, told=told, words=bool(words),
                                        threads=THREADS),
                                   ensure_ascii=False) + "\n")


def cpu():
    u = resource.getrusage(resource.RUSAGE_SELF)
    return u.ru_utime + u.ru_stime


def live_one(engine, x, end, lang, words, step=1280):
    """One clip in real time. Times are seconds after the first sample; the
    key is let go when the sound ends."""
    shown, used, start = [], cpu(), time.monotonic()

    def note(text):
        if text and (not shown or shown[-1][1] != text):
            shown.append((time.monotonic() - start, text))

    if streams(engine):
        engine.start(lang, words)
        for a in range(0, len(x), step):
            wait = start + min(len(x), a + step) / RATE - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            note(engine.feed(x[a:a + step]))
        note(engine.finish())
        return shown, time.monotonic() - start, cpu() - used
    # read the growing sound again and again; the last reading counts when
    # nothing was said after it
    gone, got = threading.Event(), {"n": 0, "text": ""}

    def reader():
        while not gone.is_set():
            n = min(len(x), int((time.monotonic() - start) * RATE))
            if n - got["n"] < RATE * 0.24 or n < RATE * 0.5:
                time.sleep(0.01)
                continue
            try:
                text = engine.whole(x[:n], lang, words)
            except Exception:
                if gone.is_set():
                    return  # called off
                raise
            got.update(n=n, text=text)
            note(text)

    t = threading.Thread(target=reader)
    t.start()
    time.sleep(len(x) / RATE)
    gone.set()
    if got["n"] < end * RATE and hasattr(engine, "cancel"):
        engine.cancel()  # what it reads now is out of date
    t.join()
    if got["n"] < end * RATE:
        got["text"] = engine.whole(x, lang, words)
        note(got["text"])
    return shown, time.monotonic() - start, cpu() - used


def live(engines, clips, folder, told, words, tries, out):
    rows = {}
    engines = {name: load() for name, load in engines.items()}
    for _ in range(tries):
        for c in clips:
            x = sound(os.path.join(folder, c["file"]))
            for name, engine in engines.items():
                shown, done, used = live_one(
                    engine, x, c["end"], c["lang"] if told else None, words)
                rows.setdefault(name, []).append(
                    (done - c["end"], done - len(x) / RATE,
                     shown[0][0] - 0.3 if shown else 9,
                     used / (len(x) / RATE), len(shown)))
                if out:
                    with open(out, "a", encoding="utf-8") as f:
                        f.write(json.dumps(dict(
                            c, engine=name, shown=shown, done=done, cpu=used,
                            long=len(x) / RATE, threads=THREADS)) + "\n")
    print("%-22s %5s  %-22s %-22s %-16s %s" % (
        "engine", "tries", "last sound to text", "key up to text",
        "first word", "cores in use"))
    for name, r in rows.items():
        r = np.array(r)
        print("%-22s %5d  %5.0f ms (90%%: %4.0f)   %5.0f ms (90%%: %4.0f)   "
              "%5.0f ms         %.1f" % (
                  name, len(r), 1000 * np.median(r[:, 0]),
                  1000 * np.quantile(r[:, 0], .9), 1000 * np.median(r[:, 1]),
                  1000 * np.quantile(r[:, 1], .9), 1000 * np.median(r[:, 2]),
                  np.mean(r[:, 3])))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["right", "live"])
    p.add_argument("models")
    p.add_argument("clips")
    p.add_argument("engine", nargs="+", choices=list(ENGINES))
    p.add_argument("--in", dest="condition", default="")
    p.add_argument("--lang", choices=["told", "auto"], default="auto")
    p.add_argument("--words", choices=["few", "menu"], nargs="?", const="few",
                   help="hints: the 30 programs of the test, or also all "
                   "names in the menu of this PC")
    p.add_argument("--tries", type=int, default=1)
    p.add_argument("--every", type=int, default=1)
    p.add_argument("--out")
    a = p.parse_args()
    with open(os.path.join(a.clips, "clips.json"), encoding="utf-8") as f:
        clips = json.load(f)
    if a.condition:
        clips = [c for c in clips if c["condition"] in a.condition.split(",")]
    clips = clips[::a.every]
    words = ()
    if a.words:
        from voice_lines import NAMES
        words = [n[0] for n in NAMES]
        if a.words == "menu":
            sys.path.insert(0, os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))))
            import qh_voice
            words = list(dict.fromkeys(words + [
                n for n, _ in qh_voice.menu_names()]))
            print("%d names given" % len(words), file=sys.stderr)

    def loader(name):
        def load():
            t = time.monotonic()
            engine = ENGINES[name](a.models)
            print("%s ready after %.2f s, %d threads" % (
                name, time.monotonic() - t, THREADS), file=sys.stderr)
            return engine
        return load
    engines = {name: loader(name) for name in a.engine}
    if a.what == "right":
        right(engines, clips, a.clips, a.lang == "told", words, a.out)
    else:
        live(engines, clips, a.clips, a.lang == "told", words, a.tries, a.out)


if __name__ == "__main__":
    main()
