"""Your own voice, in about 10 minutes:

    python3 gym/voice_me.py

A window tells you what to do: hold the space bar, say the sentence, let go.
The microphone is open only while you hold it. The sound stays in memory and
is gone at the end, unless you say there that it may be kept. The results go
to a folder that the last page names.

It measures what synthetic voices cannot tell: how well YOUR voice is heard
in three languages, quietly and with a game or film on, how long the text
takes, and when your hand arrives when you say "this" and "there".

For a test of this test: VOICE_ME_CLIPS=FOLDER uses clips in place of the
microphone, VOICE_ME_FAST=1 leaves out the comparison at the end."""
import datetime
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path[:0] = [HERE, REPO, os.path.join(REPO, "capture")]
os.environ.setdefault("QWEN_HANDS_EARS_PYTHON", os.path.join(
    REPO, ".venv", "bin", "python"))

import qh_this  # noqa: E402
import qh_voice  # noqa: E402
from voice_lines import LINES  # noqa: E402
from voice_text import errors, plain, understood  # noqa: E402

os.environ.setdefault("QWEN_HANDS_EARS_MODEL", os.path.join(
    REPO, "voice-models", "transcribe", qh_voice.MODEL))

from PySide6 import QtCore, QtGui, QtWidgets as W  # noqa: E402

OUT = os.path.expanduser("~/Code/qwen-hands-next-runs/voice/me")
CLIPS = os.environ.get("VOICE_ME_CLIPS")
QUIET = ("en04 es02 pt02 en09 es09 pt09 en11 es08 pt13 en12 es13 pt16 en14 "
         "es16 pt08").split()
NOISY = "en01 es05 pt06 en19 es15 pt19".split()
FREE = ["Ask to open the program you use most.",
        "Ask to close a window or a tab.",
        "Ask for something in a mix of two of your languages.",
        "Ask for something, and correct yourself in the middle."]
SPOTS = {"red": (.18, .35, "#e5484d"), "blue": (.82, .35, "#3e8bff"),
         "green": (.18, .78, "#30a46c"), "yellow": (.82, .78, "#f5d90a")}
POINT = [("Move this over there.", "en", "red", "blue"),
         ("Copia esto y pégalo ahí.", "es", "green", "yellow"),
         ("Move isto para ali.", "pt", "blue", "green"),
         ("Copy this and put it here.", "en", "yellow", "red"),
         ("Mueve este archivo allí.", "es", "blue", "red"),
         ("Copia isto e cola aqui.", "pt", "red", "green")]
LANGUAGE = {"en": "English", "es": "Spanish", "pt": "Portuguese"}


def pages():
    """Every page of the test: {kind, title, text, ...}."""
    lines = {k: (lang, text, must) for k, lang, text, must, _ in LINES}
    out = [{"kind": "say", "part": "warm-up", "lang": "en", "id": "count",
            "must": "",
            "title": "Is the microphone all right?", "text":
            "One, two, three, four, five."}]
    for part, keys in (("quiet", QUIET), ("with sound", NOISY)):
        if part == "with sound":
            out.append({"kind": "tell", "title": "Now with sound", "text":
                        "Start a game, a film or music with voices, as loud "
                        "as you usually have it. Then come back to this "
                        "window."})
        for k in keys:
            lang, text, must = lines[k]
            out.append({"kind": "say", "part": part, "lang": lang, "id": k,
                        "text": text, "must": must,
                        "title": "Say it in " + LANGUAGE[lang]})
    out.append({"kind": "tell", "title": "In your own words", "text":
                "You can turn the sound off again. Next come four things to "
                "ask for, as you would really say them, in any language. "
                "Afterwards press Y if it was heard right, N if not."})
    out += [{"kind": "free", "part": "own words", "title":
             "In your own words", "text": t} for t in FREE]
    out.append({"kind": "tell", "title": "This and there", "text":
                "Now you point with the mouse while you speak. Move as you "
                "naturally would: no need to be slow or exact."})
    out += [{"kind": "point", "part": "pointing", "lang": lang, "text": text,
             "id": "this%d" % k, "must": "", "from": a, "to": b, "title":
             "Point from %s to %s while you say it" % (a, b)}
            for k, (text, lang, a, b) in enumerate(POINT)]
    return out


class Window(W.QWidget):
    event_came = QtCore.Signal(object, dict)
    looked = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Your voice")
        self.setMouseTracking(True)
        self.setStyleSheet(
            "QWidget { background: #14161a; color: #e8eaed; font-size: 17pt }"
            "QPushButton { background: #2a2e35; border: 0; padding: 12px 26px;"
            " border-radius: 10px } QPushButton:hover { background: #3a3f48 }")
        self.title, self.text, self.heard, self.hint = (
            W.QLabel(alignment=QtCore.Qt.AlignCenter, wordWrap=True)
            for _ in range(4))
        for label, size, color in ((self.title, 17, "#9aa0a6"),
                                   (self.text, 34, "#ffffff"),
                                   (self.heard, 24, "#8ab4f8"),
                                   (self.hint, 19, "#c4c7cc")):
            label.setStyleSheet("font-size: %dpt; color: %s; background: "
                                "transparent" % (size, color))
            label.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.next, self.leave = W.QPushButton("Go on"), W.QPushButton(
            "Stop the test here")
        box = W.QVBoxLayout(self)
        box.setContentsMargins(90, 50, 90, 40)
        box.addWidget(self.title)
        box.addStretch(2)
        box.addWidget(self.text)
        box.addSpacing(30)
        box.addWidget(self.heard)
        box.addStretch(3)
        box.addWidget(self.hint)
        row = W.QHBoxLayout()
        for b in (self.leave, self.next):
            b.setFocusPolicy(QtCore.Qt.NoFocus)  # the space bar is to talk
            row.addWidget(b)
        row.insertStretch(1)
        box.addLayout(row)
        self.next.clicked.connect(self.go_on)
        self.leave.clicked.connect(self.finish)
        self.event_came.connect(self.on_event)
        self.looked.connect(self.on_look)
        self.pages, self.at, self.rows = pages(), -1, []
        self.ears, self.trail, self.looks = None, [], []
        self.waits, self.done, self.problem = False, False, None
        self.folder = tempfile.mkdtemp(
            prefix="qh-voice-me-", dir=os.environ.get("XDG_RUNTIME_DIR"))
        self.page = {"kind": "tell"}
        self.say("Your voice", "About 10 minutes. You read short sentences "
                 "aloud, and point at things with the mouse.",
                 "The microphone is open only while you hold the space bar. "
                 "Nothing leaves this PC.")

    def say(self, title, text, hint, heard=""):
        self.title.setText(title)
        self.text.setText(text)
        self.hint.setText(hint)
        self.heard.setText(heard)

    # -- pages --

    def go_on(self):
        if self.ears or self.done:
            return
        if self.at >= 0 and self.waits:
            self.rows.append(dict(self.page, skipped=True))
        self.at += 1
        if self.at >= len(self.pages):
            self.finish()
            return
        self.page, self.trail = self.pages[self.at], []
        p, left = self.page, len(self.pages) - self.at
        self.waits = p["kind"] != "tell"
        self.next.setText("Go on" if not self.waits else "Skip this one")
        self.say("%s        %d to go" % (p["title"], left), p["text"],
                 "Hold the space bar, say it, let go." if self.waits else
                 "Click “Go on” when you are ready.")
        self.update()

    # -- the space bar --

    def keyPressEvent(self, e):
        if e.isAutoRepeat() or self.done:
            return
        if e.key() == QtCore.Qt.Key_Space and self.waits and not self.ears:
            self.pressed, self.released = time.monotonic(), None
            self.heard.setText("…")
            self.hint.setText("Listening. Let go when you have finished.")
            wav = os.path.join(self.folder, "%03d.wav" % self.at)
            events = self.events = []
            file = CLIPS and os.path.join(CLIPS, "quiet", "%s-%s.wav" % (
                self.page.get("id", "en01"), {"en": "ryan", "es": "davefx",
                                              "pt": "faber"}[self.page.get(
                                                  "lang", "en")]))
            try:
                self.ears = qh_voice.Ears(lambda ev: self.event_came.emit(
                    events, ev), file, ["--keep", wav])
            except OSError as problem:
                self.hint.setText(str(problem))
        elif e.key() in (QtCore.Qt.Key_Y, QtCore.Qt.Key_N) and \
                self.page["kind"] == "free" and self.rows and \
                self.rows[-1].get("text") == self.page["text"] and \
                not self.ears:
            self.rows[-1]["ok"] = e.key() == QtCore.Qt.Key_Y
            self.go_on()

    def keyReleaseEvent(self, e):
        if e.key() == QtCore.Qt.Key_Space and not e.isAutoRepeat() and \
                self.ears and self.released is None:
            self.released = time.monotonic()
            self.hint.setText("…")
            self.ears.stop()

    def on_event(self, events, event):
        if events is not self.events or not self.ears:
            return
        events.append(event)
        kind = event["is"]
        if kind == "text":
            self.heard.setText(event["text"])
        elif kind in ("final", "error", "ended"):
            self.ears = None
            if self.released is None:
                self.released = time.monotonic()
            if kind == "final":
                self.result(event)
            else:
                self.heard.setText("")
                self.hint.setText("That did not work (%s). Hold the space "
                                  "bar and try again." % event.get("text"))

    def result(self, final):
        p, text = self.page, final["text"]
        if not text:
            self.heard.setText("")
            self.hint.setText("Nothing was heard. Is the right microphone "
                              "chosen in the sound settings? Hold the space "
                              "bar and try again.")
            return
        first = next((ev["at"] for ev in self.events
                      if ev["is"] == "text"), None)
        row = dict(
            p, heard=text, words=final["words"], file="%03d.wav" % self.at,
            sound_s=final["began"] - self.pressed,
            held_s=self.released - self.pressed,
            text_s=max(0.0, final["at"] - self.released),
            first_s=first and first - self.pressed)
        if p["kind"] != "free":
            row["wrong"], row["of"] = errors(
                plain(p["text"], p["lang"]), plain(text, p["lang"]))
            row["ok"] = understood(text, p["must"], p["lang"]) \
                if p["must"] else row["wrong"] == 0
        if p["kind"] == "point":
            began = final["began"]
            words = [(w, a + began, b + began) for w, a, b in final["words"]]
            row["trail"] = [(t - began, x, y) for t, x, y in self.trail]
            points = qh_this.pointed(words, self.trail)
            row["points"] = [(q.word, q.x, q.y, self.nearest(q.x, q.y))
                             for q in points]
            row["placed"] = [q[3] for q in row["points"]] == [
                p["from"], p["to"]]
        self.rows.append(row)
        self.save()
        self.heard.setText(text)
        if p["kind"] == "free":
            self.waits = False
            self.hint.setText("Was that heard right?   Y  yes      N  no")
        else:
            self.waits = False
            self.hint.setText("%.2f s after you let go." % row["text_s"])
            QtCore.QTimer.singleShot(1100, self.go_on)

    # -- pointing --

    def spot(self, name):
        x, y, color = SPOTS[name]
        return QtCore.QPointF(x * self.width(), y * self.height()), color

    def nearest(self, x, y):
        return min(SPOTS, key=lambda n: QtCore.QLineF(
            self.spot(n)[0], QtCore.QPointF(x, y)).length())

    def paintEvent(self, _):
        if self.page["kind"] != "point":
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        for name in SPOTS:
            at, color = self.spot(name)
            p.setBrush(QtGui.QColor(color))
            p.setPen(QtCore.Qt.NoPen)
            p.drawEllipse(at, 46, 46)

    def mouseMoveEvent(self, e):
        self.where = e.position()
        if self.page["kind"] == "point":
            self.trail.append((time.monotonic(), e.position().x(),
                               e.position().y()))
            if not getattr(self, "timer", None):
                self.timer = QtCore.QTimer(singleShot=True, interval=150)
                self.timer.timeout.connect(self.look)
            self.timer.start()

    def look(self):
        """At rest: does qh-capture find the pointer where Qt has it?"""
        if len(self.looks) > 40 or not self.isFullScreen():
            return
        at, size = self.where, self.screen().size()
        name = self.screen().name()

        def work():
            import client
            cap = client.Capture(env=dict(os.environ, QH_CAPTURE_OUTPUT=name))
            try:
                cap.grab(0, 0, 8, 8)  # it has started
                start = time.monotonic()
                got = cap.where(size.width(), size.height())
                self.looked.emit({"qt": (at.x(), at.y()), "found": got,
                                  "s": time.monotonic() - start})
            except (OSError, RuntimeError) as e:
                self.looked.emit({"error": str(e)})
            finally:
                cap.close()
        threading.Thread(target=work, daemon=True).start()

    def on_look(self, result):
        if "error" in result or abs(self.where.x() - result["qt"][0]) + abs(
                self.where.y() - result["qt"][1]) < 2:  # it still rests there
            self.looks.append(result)

    # -- the end --

    def save(self):
        with open(os.path.join(self.folder, "result.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"rows": self.rows, "looks": self.looks,
                       "threads": qh_voice.THREADS}, f, ensure_ascii=False,
                      indent=1)

    def finish(self):
        if self.done:
            return
        self.done, self.page = True, {"kind": "tell"}
        self.update()
        self.next.hide(), self.leave.hide()
        self.save()
        if not any(r.get("heard") for r in self.rows):
            shutil.rmtree(self.folder)
            self.close()
            return
        self.say("Nearly done", "Reading your sentences once more with the "
                 "second-best engine, to compare.", "Less than two minutes. "
                 "You can do something else.")
        threading.Thread(target=self.compare, daemon=True).start()

    def compare(self):
        clips = [dict(r, condition=r["part"].replace(" ", "-"), voice="you",
                      end=r["held_s"]) for r in self.rows
                 if r.get("wrong") is not None and r["part"] != "warm-up"]
        with open(os.path.join(self.folder, "clips.json"), "w") as f:
            json.dump(clips, f, ensure_ascii=False)
        if clips and not os.environ.get("VOICE_ME_FAST"):
            r = subprocess.run(
                [os.environ["QWEN_HANDS_EARS_PYTHON"], os.path.join(
                    HERE, "voice_engines.py"), "right", os.path.join(
                        REPO, "voice-models"), self.folder, "unified",
                 "cohere", "--out", os.path.join(self.folder, "both.jsonl")],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            self.problem = r.returncode and r.stderr.strip()[-300:]
        QtCore.QMetaObject.invokeMethod(self, "ask_to_keep",
                                        QtCore.Qt.QueuedConnection)

    @QtCore.Slot()
    def ask_to_keep(self):
        out = os.path.join(OUT, datetime.datetime.now().strftime(
            "%Y-%m-%d-%H%M"))
        os.makedirs(out, exist_ok=True)
        text = summary(self.rows, self.looks, os.path.join(
            self.folder, "both.jsonl"))
        if self.problem:
            text += "\nThe engines were not compared: %s\n" % self.problem
        with open(os.path.join(out, "summary.txt"), "w",
                  encoding="utf-8") as f:
            f.write(text)
        for name in ("result.json", "both.jsonl"):
            if os.path.exists(os.path.join(self.folder, name)):
                shutil.copy(os.path.join(self.folder, name), out)
        self.out = out
        print(text)
        self.say("Done, thank you", "May the recordings be kept on this PC, "
                 "to compare other engines later without you?",
                 "The results are in\n" + out)
        for button, word, keep in ((self.leave, "No, delete them", False),
                                   (self.next, "Yes, keep them", True)):
            button.clicked.disconnect()
            button.setText(word)
            button.show()
            button.clicked.connect(lambda _, k=keep: self.end(k))

    def end(self, keep):
        if keep:
            shutil.copytree(self.folder, os.path.join(self.out, "sound"),
                            dirs_exist_ok=True)
        self.close()

    def closeEvent(self, e):
        shutil.rmtree(self.folder, ignore_errors=True)


def summary(rows, looks, both):
    """The results in words."""
    out = ["Your voice, %s" % datetime.datetime.now().strftime(
        "%d %b %Y, %H:%M"), ""]
    heard = [r for r in rows if r.get("heard")]

    def middle(values):
        values = [v for v in values if v is not None]
        return statistics.median(values) if values else float("nan")
    out += ["Microphone: first sound %.0f ms after the key went down." % (
        1000 * middle([r["sound_s"] for r in heard])),
            "The key went up %.2f s after your last word." % middle(
                [r["held_s"] - r["sound_s"] - r["words"][-1][2]
                 for r in heard if r["words"]]), "",
        "%-12s %-11s %-11s %-12s %s" % ("part", "language", "understood",
                                        "wrong words", "text after the key "
                                        "went up")]
    for part in ("quiet", "with sound"):
        for lang in ("en", "es", "pt"):
            mine = [r for r in heard if r["part"] == part and
                    r.get("lang") == lang]
            if mine:
                out.append("%-12s %-11s %2d of %-6d %3.0f %%        %.2f s" % (
                    part, LANGUAGE[lang], sum(r["ok"] for r in mine),
                    len(mine), 100 * sum(r["wrong"] for r in mine) /
                    sum(r["of"] for r in mine),
                    middle([r["text_s"] for r in mine])))
    mine = [r for r in heard if r["part"] == "own words" and "ok" in r]
    if mine:
        out.append("%-12s %-11s %2d of %d" % (
            "own words", "any", sum(r["ok"] for r in mine), len(mine)))
    mine = [r for r in heard if r["part"] == "pointing"]
    if mine:
        out += ["", "Pointing: both places right in %d of %d sentences." % (
            sum(r["placed"] for r in mine), len(mine))]
    found = [v for v in looks if v.get("found")]
    if looks:
        out.append("The pointer was found in the picture %d of %d times%s." % (
            len(found), len(looks), ", %.0f px off, in %.0f ms" % (middle(
                [abs(v["found"][0] - v["qt"][0]) + abs(
                    v["found"][1] - v["qt"][1]) for v in found]),
                1000 * middle([v["s"] for v in found])) if found else ""))
    if os.path.exists(both):
        with open(both, encoding="utf-8") as f:
            again = [json.loads(line) for line in f]
        out += ["", "The same recordings, both engines:"]
        for engine in dict.fromkeys(r["engine"] for r in again):
            mine = [r for r in again if r["engine"] == engine]
            out.append("  %-8s understood %d of %d, wrong words %.0f %%" % (
                engine, sum(r["ok"] for r in mine), len(mine),
                100 * sum(r["wrong"] for r in mine) /
                sum(r["of"] for r in mine)))
    out += ["", "What was not understood:"] + [
        "  %-10s said %r, heard %r" % (r["part"], r["text"], r["heard"])
        for r in heard if r.get("ok") is False]
    return "\n".join(out) + "\n"


def main():
    for path in qh_voice.ears_place():
        if not os.path.exists(path):
            sys.exit("%s is missing: run python3 qh_talk.py --setup" % path)
    app = W.QApplication(sys.argv[:1])
    window = Window()
    window.showFullScreen()
    app.exec()


if __name__ == "__main__":
    main()
