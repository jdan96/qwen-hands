"""Make the test speech for gym/voice_engines.py with Piper voices, as files;
nothing is played.

    PIPER_PYTHON gym/voice_say.py OUT_FOLDER VOICE_FOLDER... [--more]

Each clip is OUT/<condition>/<id>-<voice>.wav (16 kHz, one channel, 0.3 s
before the first word, 0.25 s after the last) and a line in OUT/clips.json:
{file, id, lang, voice, condition, text, must, end: when the last word
ends}. A synthetic voice is easier than a person: it
has one accent, never mumbles and stands at one distance from the microphone.
--more: only OUT/more, the sentences of the other tests.
"""
import glob
import json
import os
import sys
import wave

from voice_calm import onnx_options  # before numpy: it sets the thread counts

import numpy as np

from voice_lines import LINES, MORE, NAMES, OPEN

RATE = 16000
# voice file, speaker, short name. The l2arctic ones speak English with the
# accent of a Spanish speaker.
VOICES = {
    "en": [("en_US-ryan-high", None, "ryan"),
           ("en_US-l2arctic-medium", "EBVS", "ebvs"),
           ("en_US-l2arctic-medium", "NJS", "njs")],
    "es": [("es_ES-davefx-medium", None, "davefx"),
           ("es_ES-sharvard-medium", "F", "sharvard")],
    "pt": [("pt_BR-faber-medium", None, "faber")],
}
SPEED = {"fast": 0.72, "slow": 1.4}


def resampled(x, rate):
    """x at 16 kHz (through its spectrum: the clips are short)."""
    n = int(round(len(x) * RATE / rate))
    spectrum = np.fft.rfft(x)
    out = np.zeros(n // 2 + 1, dtype=complex)
    m = min(len(out), len(spectrum))
    out[:m] = spectrum[:m]
    return np.fft.irfft(out, n) * n / len(x)


def pink(n, rnd):
    f = np.fft.rfftfreq(n, 1 / RATE)
    s = rnd.normal(size=len(f)) + 1j * rnd.normal(size=len(f))
    s /= np.sqrt(np.maximum(f, 40))
    x = np.fft.irfft(s, n)
    return x / np.sqrt(np.mean(x ** 2))


def game(n, rnd):
    """Something like a game: a chord that changes, drums, shots."""
    t = np.arange(n) / RATE
    x = np.zeros(n)
    beat = 0.46
    for bar in range(int(t[-1] / (4 * beat)) + 1):
        a, b = (int(k * 4 * beat * RATE) for k in (bar, bar + 1))
        root = rnd.choice([110.0, 130.8, 146.8, 98.0])
        for f in (1, 1.26, 1.5, 2, 3.01):
            x[a:b] += 0.18 * np.sign(np.sin(
                2 * np.pi * root * f * t[a:b])) / f
    for k in range(int(t[-1] / (beat / 2)) + 1):
        a = int(k * beat / 2 * RATE)
        m = min(n - a, int(0.16 * RATE))
        if m <= 0:
            break
        fall = np.exp(-np.arange(m) / (0.03 * RATE))
        x[a:a + m] += fall * (rnd.normal(size=m) * 0.5 if k % 2 else 1.4 *
                              np.sin(2 * np.pi * 62 * np.arange(m) / RATE))
    for _ in range(1 + int(t[-1])):  # shots
        a = rnd.integers(0, n)
        m = min(n - a, int(0.5 * RATE))
        x[a:a + m] += 1.3 * rnd.normal(size=m) * np.exp(
            -np.arange(m) / (0.09 * RATE))
    return x / np.sqrt(np.mean(x ** 2))


class Speaker:
    def __init__(self, folders):
        self.folders, self.loaded = folders, {}

    def voice(self, name):
        if name not in self.loaded:
            from piper_tts import PiperVoice
            path = next(p for d in self.folders for p in
                        glob.glob(os.path.join(d, name + ".onnx")))
            voice = self.loaded[name] = PiperVoice.load(path)
            import onnxruntime
            voice.session = onnxruntime.InferenceSession(
                path, onnx_options(), providers=["CPUExecutionProvider"])
        return self.loaded[name]

    def say(self, text, name, who, speed=1.0):
        """The sound, at 16 kHz."""
        from piper_tts import SynthesisConfig
        voice = self.voice(name)
        number = None if who is None else voice.config.speaker_id_map[who]
        return np.concatenate([
            resampled(chunk.audio_float_array, chunk.sample_rate)
            for chunk in voice.synthesize(text, SynthesisConfig(
                speaker_id=number, length_scale=speed))])


def save(path, x):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def loud_end(x):
    """Where the last sound of the speech ends, in seconds."""
    frame = RATE // 100
    level = np.sqrt(np.mean(x[:len(x) // frame * frame].reshape(
        -1, frame) ** 2, axis=1))
    return (np.nonzero(level > 0.02 * level.max())[0][-1] + 1) / 100


def main(out, *folders):
    more = "--more" in folders
    folders = [f for f in folders if f != "--more"]
    speaker, clips, rnd = Speaker(folders), [], np.random.default_rng(3)
    babble = np.concatenate([speaker.say(
        "The enemy is behind the gate, take the left road and hold your fire "
        "until I give the word. We lost two men at the river last night.",
        "en_US-ryan-high", None), speaker.say(
        "Tenemos que salir de aquí antes de que vuelvan, coge las llaves del "
        "coche y no mires atrás.", "es_ES-sharvard-medium", "M")])

    def clip(condition, key, lang, text, must, say, voice, speed=1.0,
             under=None, snr=0):
        file, who, short = voice
        x = speaker.say(say or text, file, who, speed)
        x = x * 0.1 / np.sqrt(np.mean(x ** 2))  # all equally loud
        end = loud_end(x)
        before = 0.3
        x = np.concatenate([np.zeros(int(before * RATE)),
                            x[:int((end + 0.25) * RATE)],
                            np.zeros(max(0, int((end + 0.25) * RATE)
                                         - len(x)))])
        if under is not None:
            x = x + under(len(x)) * 0.1 / 10 ** (snr / 20)
        else:
            x = x + rnd.normal(size=len(x)) * 0.0004  # no room is silent
        x *= min(1, 0.95 / np.abs(x).max())
        path = "%s/%s-%s.wav" % (condition, key, short)
        save(os.path.join(out, path), x)
        clips.append({"file": path, "id": key, "lang": lang, "voice": short,
                      "condition": condition, "text": text, "must": must,
                      "end": round(before + end, 3)})

    def talk(n):
        a = rnd.integers(0, len(babble) - n) if len(babble) > n else 0
        x = np.resize(babble[a:], n)
        return x / np.sqrt(np.mean(x ** 2))

    for key, lang, text in MORE:
        clip("more", key, lang, text, "", None, VOICES[lang][0])
    del clips[:]
    if more:
        return
    for key, lang, text, must, say in LINES:
        for voice in VOICES[lang]:
            clip("quiet", key, lang, text, must, say, voice)
        one = VOICES[lang][int(key[2:]) % len(VOICES[lang])]
        for name, speed in SPEED.items():
            clip(name, key, lang, text, must, say, one, speed)
        clip("room", key, lang, text, must, say, one,
             under=lambda n: pink(n, rnd), snr=12)
        clip("game", key, lang, text, must, say, one,
             under=lambda n: game(n, rnd), snr=8)
        clip("talk", key, lang, text, must, say, one, under=talk, snr=10)
    for i, (name, es, pt) in enumerate(NAMES):
        for lang, spelled in (("en", None), ("es", es), ("pt", pt)):
            clip("names", "%sn%02d" % (lang, i), lang,
                 OPEN[lang].format(name), name,
                 OPEN[lang].format(spelled or name),
                 VOICES[lang][i % len(VOICES[lang])])
    with open(os.path.join(out, "clips.json"), "w", encoding="utf-8") as f:
        json.dump(clips, f, ensure_ascii=False, indent=0)
    print(len(clips), "clips,", round(sum(
        c["end"] for c in clips) / 60, 1), "minutes")


if __name__ == "__main__":
    main(*sys.argv[1:])
