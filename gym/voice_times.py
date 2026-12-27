"""When does a model say that a word was said? "This" and "there" need it.

    PIPER_PYTHON gym/voice_times.py make OUT VOICE_FOLDER...
    .venv/bin/python gym/voice_times.py check OUT MODEL.gguf...

Each clip is two phrases with a pause of known length between them, so the
begin of the first word of each phrase and the end of its last word are known
from the sound itself. The pointing word is the last or the first of one."""
import json
import os
import sys

import voice_calm  # noqa: F401  (before numpy: 3 threads, lowest priority)

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
RATE = 16000
PHRASES = [
    ("en", "Move this", "over there."), ("en", "Copy that", "and put it here."),
    ("en", "This one", "goes there."), ("en", "Open this", "and close that."),
    ("en", "Drag this one", "to here."),
    ("es", "Mueve esto", "para allá."), ("es", "Copia esto", "y pégalo ahí."),
    ("es", "Este", "va aquí."), ("es", "Abre este", "y cierra ese."),
    ("es", "Pon esto", "allí."),
    ("pt", "Move isto", "para ali."), ("pt", "Copia isto", "e cola aqui."),
    ("pt", "Este", "vai ali."), ("pt", "Abre este", "e fecha esse."),
    ("pt", "Põe isto", "aí.")]
PAUSES = 0.25, 0.6, 1.2


def edges(x):
    """(begin, end) of the sound in x, in samples."""
    level = np.sqrt((x[:len(x) // 160 * 160].reshape(-1, 160) ** 2).mean(1))
    loud = np.nonzero(level > 0.04 * level.max())[0]
    return loud[0] * 160, (loud[-1] + 1) * 160


def make(out, *folders):
    from voice_say import VOICES, Speaker, save
    speaker, clips, rnd = Speaker(folders), [], np.random.default_rng(5)
    for n, (lang, one, two) in enumerate(PHRASES):
        for k, pause in enumerate(PAUSES):
            voice, who, short = VOICES[lang][(n + k) % len(VOICES[lang])]
            parts, times = [np.zeros(int(0.4 * RATE))], []
            for phrase in (one, two):
                x = speaker.say(phrase, voice, who)
                x = x * 0.1 / np.sqrt(np.mean(x ** 2))
                a, b = edges(x)
                at = sum(map(len, parts))
                times += [at / RATE, (at + b - a) / RATE]
                parts += [x[a:b], np.zeros(int(pause * RATE))]
            x = np.concatenate(parts[:-1] + [np.zeros(RATE // 4)])
            x += rnd.normal(size=len(x)) * 0.0004
            name = "%02d-%d-%s.wav" % (n, k, short)
            save(os.path.join(out, name), x * min(1, 0.95 / np.abs(x).max()))
            clips.append({"file": name, "lang": lang, "times": times, "text":
                          [one, two], "pause": pause})
    with open(os.path.join(out, "clips.json"), "w", encoding="utf-8") as f:
        json.dump(clips, f, ensure_ascii=False)
    print(len(clips), "clips")


def check(out, *models):
    import qh_this
    import transcribe_cpp
    from voice_engines import plain, sound
    transcribe_cpp.set_log_callback(lambda *a: None)
    with open(os.path.join(out, "clips.json"), encoding="utf-8") as f:
        clips = json.load(f)
    for path in models:
        session = transcribe_cpp.Model(path, backend="cpu").session(
            n_threads=voice_calm.THREADS)
        off, both, missed = [[], [], [], []], [], 0
        for c in clips:
            r = session.run(sound(os.path.join(out, c["file"])),
                            timestamps="word")
            words = [(w.text.strip(), w.t0_ms / 1000, w.t1_ms / 1000)
                     for w in r.words]
            said = [len(p.split()) for p in c["text"]]
            if len(words) != sum(said):  # it heard other words
                missed += 1
                continue
            first = words[:said[0]], words[said[0]:]
            for i, (got, true) in enumerate(zip(
                    (first[0][0][1], first[0][-1][2], first[1][0][1],
                     first[1][-1][2]), c["times"])):
                off[i].append(got - true)
            # somebody rests on one place for each phrase and moves in the
            # pause: do the pointing words get the right one?
            a, b, d, e = c["times"]
            trail = [(a - .3, 100, 100), (b + c["pause"] * .3, None, None),
                     (d - c["pause"] * .3, 900, 500)]
            which = qh_this.pointing([w for w, _, _ in words])
            got = qh_this.pointed(words, trail)
            want = [100 if i < said[0] else 900 for i in which]
            both.append(bool(want) and [p.x for p in got] == want)
        print("%s: %d clips, %d heard with other words" % (
            os.path.basename(path), len(clips), missed))
        for name, values in zip(("first word begins", "last word before the "
                                 "pause ends", "first word after it begins",
                                 "last word ends"), off):
            values = np.array(values)
            print("  %-32s %+5.0f ms (from %+.0f to %+.0f)" % (
                name, 1000 * np.median(values),
                1000 * np.quantile(values, .1),
                1000 * np.quantile(values, .9)))
        print("  every pointing word got its place: %d of %d" % (
            sum(both), len(both)))


if __name__ == "__main__":
    {"make": make, "check": check}[sys.argv[1]](*sys.argv[2:])
