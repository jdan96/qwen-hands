"""The real listener (qh_ears.py) on test clips, as if each were spoken now:

    .venv/bin/python gym/voice_live.py CLIPS MODEL.gguf... [--in quiet]
        [--every N] [--tries N] [--threads N] [--out FILE] [--menu]

The models take turns on each clip. The process starts with the key press,
the key goes up at the end of the clip, 0.25 s after the last sound. It also
tells when a step could start while the sentence was still being said."""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import voice_calm  # noqa: E402,F401  (3 threads at the lowest priority)
import qh_early  # noqa: E402
from voice_engines import errors, named, plain, understood  # noqa: E402
from voice_lines import NAMES  # noqa: E402

NAMED = {"program": qh_early.Names((n[0], n[0]) for n in NAMES),
         "window": qh_early.Names({"Discord": 1}),
         "control": qh_early.Names({
             w: w for w in ("Save", "Settings", "Guardar", "Ajustes",
                            "Salvar", "Configurações", "Download")})}


def once(clip, folder, model, threads):
    path = os.path.join(folder, clip["file"])
    with wave.open(path) as f:
        long = f.getnframes() / f.getframerate()
    pressed = time.monotonic()
    p = subprocess.Popen(
        [sys.executable, os.path.join(os.path.dirname(HERE), "qh_ears.py"),
         model, "--threads", str(threads), "--file", path], text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL)
    steps, early, texts, final = qh_early.Listener(NAMED), None, [], None
    for line in p.stdout:
        m = json.loads(line)
        if m["is"] == "recording":
            began = m["at"]
        elif m["is"] == "text":
            texts.append((m["at"] - began, m["text"], m["sure"]))
            step = steps.feed(m["text"])
            early = early or step and (m["at"] - began, step[:2])
        elif m["is"] == "final":
            final = m
        else:
            raise SystemExit(m)
    p.stdin.close()
    p.wait()
    text = final["text"]
    step = steps.feed(text, over=True)
    at = final["at"] - began
    wrong, of = errors(plain(clip["text"], clip["lang"]),
                       plain(text, clip["lang"]))
    ok = named(text, clip["must"]) if clip["condition"] == "names" else \
        understood(text, clip["must"], clip["lang"]) if clip["must"] else \
        not wrong
    return dict(
        clip, model=os.path.basename(model), heard=text, ok=ok, wrong=wrong,
        of=of, long=long, ready=began - pressed, texts=texts, words=final[
            "words"], up_to_text=at - long, sound_to_text=at - clip.get(
            "end", long), early=early, last_step=step and step[:2],
        threads=threads)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("clips")
    p.add_argument("model", nargs="+")
    p.add_argument("--in", dest="condition", default="")
    p.add_argument("--every", type=int, default=1)
    p.add_argument("--tries", type=int, default=1)
    p.add_argument("--threads", type=int, default=voice_calm.THREADS)
    p.add_argument("--out")
    a = p.parse_args()
    with open(os.path.join(a.clips, "clips.json"), encoding="utf-8") as f:
        clips = [c for c in json.load(f) if not a.condition or
                 c["condition"] in a.condition.split(",")][::a.every]
    rows = []
    for _ in range(a.tries):
        for clip in clips:
            for model in a.model:
                rows.append(once(clip, a.clips, model, a.threads))
                if a.out:
                    with open(a.out, "a", encoding="utf-8") as f:
                        f.write(json.dumps(rows[-1], ensure_ascii=False) +
                                "\n")

    def ms(values, q=0.5):
        values = sorted(values)
        return 1000 * values[min(len(values) - 1, int(q * len(values)))]
    for model in a.model:
        mine = [r for r in rows if r["model"] == os.path.basename(model)]
        early = [r for r in mine if r["early"]]
        print("%s, %d threads, %d tries\n"
              "  understood %d, wrong words %.1f %%\n"
              "  key up to text %.0f ms (90 %%: %.0f), last sound to text "
              "%.0f ms (90 %%: %.0f)\n"
              "  first words shown %.0f ms after they began, then %.1f "
              "readings a second" % (
                  os.path.basename(model), a.threads, len(mine),
                  sum(r["ok"] for r in mine),
                  100 * sum(r["wrong"] for r in mine) / sum(
                      r["of"] for r in mine),
                  ms([r["up_to_text"] for r in mine]),
                  ms([r["up_to_text"] for r in mine], .9),
                  ms([r["sound_to_text"] for r in mine]),
                  ms([r["sound_to_text"] for r in mine], .9),
                  ms([r["texts"][0][0] - 0.3 for r in mine if r["texts"]]),
                  statistics.mean(len(r["texts"]) / r["long"]
                                  for r in mine)))
        if early:
            print("  %d steps started while they spoke, %.0f ms before the "
                  "key went up" % (len(early), ms(
                      [r["long"] - r["early"][0] for r in early])))


if __name__ == "__main__":
    main()
