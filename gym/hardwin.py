#!/usr/bin/env python3
"""A window of letters.py as a program that can be clicked, to try hard
lettering end to end on the hidden desktop.

    python3 gym/hardwin.py KIND FONT STYLE SEED LOG [ZOOM]

Every click adds a line to LOG: [the words that were clicked, those of its
row], or null for a click on nothing. Buttons without an entry of their own
(switched off) count as nothing too.
"""

import json
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

import letters


class Window(QWidget):
    def __init__(self, how, log, zoom):
        super().__init__()
        self.setWindowTitle("Shop")
        self.how, self.log, self.zoom = how, log, zoom
        self.clicks, self.at = 0, 0
        self.moves = how[2] in ("outline", "lively")
        self.frames = [None] * (24 if self.moves else 1)
        self.resize(int(letters.W * zoom), int(letters.H * zoom))
        if self.moves:
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.step)
            self.timer.start(90)

    def step(self):
        self.at = (self.at + 1) % len(self.frames)
        self.update()

    def frame(self):
        """(the picture now, its Screen)."""
        if self.frames[self.at] is None:
            s = letters.screen(*self.how, frame=self.at, scale=self.zoom)
            s.write("Clicks: %d" % self.clicks, 700, 650, self.how[1], 14,
                    s.style["ink"])
            a = s.picture()
            self.frames[self.at] = QImage(
                a.tobytes(), a.shape[1], a.shape[0], 3 * a.shape[1],
                QImage.Format_RGB888).copy(), s
        return self.frames[self.at]

    def paintEvent(self, _):
        picture, s = self.frame()
        p = QPainter(self)
        panel = s.style["panel"]
        p.fillRect(self.rect(), QColor(*(panel if isinstance(panel, tuple)
                                         else (90, 60, 80))))
        p.drawImage(0, 0, picture)
        p.end()

    def mousePressEvent(self, event):
        x, y = event.position().x(), event.position().y()
        hit = [[words, near] for words, near, b in self.frame()[1].asks
               if b and b[0] - 12 <= x <= b[0] + b[2] + 12 and
               b[1] - 8 <= y <= b[1] + b[3] + 8]
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(hit[0] if hit else None) + "\n")
        self.clicks += 1
        self.frames = [None] * len(self.frames)
        self.update()


if __name__ == "__main__":
    app = QApplication(sys.argv[:1])
    kind, font, style, seed, log = sys.argv[1:6]
    w = Window((kind, font, style, int(seed)), log,
               float(sys.argv[6]) if len(sys.argv) > 6 else 1.0)
    w.show()
    sys.exit(app.exec())
