"""Is the pointer where qh-capture's "where" says? On the hidden desktop only,
in a niri of its own or in the sway that is there:

    python3 qh_hidden.py gym/in_niri.sh python3 gym/voice_where.py [tries]

A window with buttons (arrow), a text (bar), links (hand) and a film that
plays in one corner; the pointer of the hidden desktop goes to random places
in it."""
import os
import random
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), os.path.join(
    os.path.dirname(HERE), "capture")]
SIZE = tuple(map(int, os.environ.get(
    "QWEN_HANDS_HIDDEN_SIZE", "1600x1000").split("x")))


def window():
    from PySide6 import QtCore, QtGui, QtWidgets as W
    app = W.QApplication([])
    win = W.QWidget()
    grid = W.QGridLayout(win)
    text = W.QPlainTextEdit("Some words to read. " * 200)
    links = W.QLabel("<br>".join('<a href="x">a link number %d in a list of '
                                 'many</a>' % n for n in range(22)))
    buttons = W.QWidget()
    rows = W.QGridLayout(buttons)
    for n in range(30):
        rows.addWidget(W.QPushButton("Button %d" % n), n // 5, n % 5)

    class Film(W.QWidget):
        def paintEvent(self, _):
            p = QtGui.QPainter(self)
            if "--film" in sys.argv:
                for y in range(0, self.height(), 40):
                    for x in range(0, self.width(), 40):
                        p.fillRect(x, y, 40, 40, QtGui.QColor(
                            random.getrandbits(24)))
    film = Film()
    clock = QtCore.QTimer(interval=16, timeout=film.update)
    clock.start()
    for n, w in enumerate((text, links, buttons, film)):
        grid.addWidget(w, n // 2, n % 2)
    for n in (0, 1):
        grid.setRowStretch(n, 1), grid.setColumnStretch(n, 1)
    win.showFullScreen()
    app.exec()


def main():
    import client
    import qh_hidden
    tries = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    here = os.environ["WAYLAND_DISPLAY"]
    os.environ["WAYLAND_DISPLAY"] = os.environ.get("OUTER_DISPLAY", here)
    seat = qh_hidden.Seat(SIZE)
    os.environ["WAYLAND_DISPLAY"] = here
    eyes = client.Capture()
    w, h = SIZE
    places = {"text": (0, 0), "links": (1, 0), "buttons": (0, 1),
              "film": (1, 1)}
    for more in ([], ["--film"]):
        p = subprocess.Popen([sys.executable, __file__, "--window", *more])
        try:
            time.sleep(2.5)
            rnd = random.Random(1)
            for name, (cx, cy) in places.items():
                off, took, none = [], [], 0
                for _ in range(tries):
                    x = int((cx + rnd.uniform(.08, .92)) * w / 2)
                    y = int((cy + rnd.uniform(.08, .92)) * h / 2)
                    seat.write(3, 0, x), seat.write(3, 1, y), seat.syn()
                    time.sleep(0.05)
                    start = time.monotonic()
                    got = eyes.where(w, h)
                    took.append(1000 * (time.monotonic() - start))
                    if got is None:
                        none += 1
                    else:
                        off.append((abs(got[0] - x) + abs(got[1] - y),
                                    got[0] - x, got[1] - y))
                off.sort()
                print("%-10s pointer over %-8s %d tries, not found %d, off by "
                      "%s px (worst %s), %.0f ms (longest %.0f)" % (
                          "film plays" if more else "quiet", name, tries,
                          none, "%.0f" % off[len(off) // 2][0] if off else "-",
                          "%.0f" % off[-1][0] if off else "-",
                          sorted(took)[len(took) // 2], max(took)),
                      off[len(off) // 2][1:] if off else "", flush=True)
        finally:
            p.terminate()
            p.wait()
    # nothing else on the screen moves
    seat.close(), eyes.close()


if __name__ == "__main__":
    window() if "--window" in sys.argv else main()
