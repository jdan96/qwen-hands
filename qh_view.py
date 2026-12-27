#!/usr/bin/env python3
"""A small live view of the hidden desktop, to watch only: clicks and keys on
it do nothing in there. Closing it does not stop the work.

qh_hidden.py starts both halves when QWEN_HANDS_HIDDEN_VIEW=1:
  qh_view.py --camera FILE   inside: a new picture in FILE whenever it changes
  qh_view.py FILE            outside, on the user's screen: shows FILE
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SIDE = 960          # pixels of the picture's longer side
EVERY_S = 0.1       # at most ten pictures a second


def camera(path):
    import json
    import subprocess
    from PIL import Image
    sys.path.insert(0, os.path.join(HERE, "capture"))
    import client
    screen = json.loads(subprocess.check_output(
        ["swaymsg", "-t", "get_outputs", "-r"]))[0]["rect"]
    size = screen["width"], screen["height"]
    cap = client.Capture()
    while True:
        start = time.monotonic()
        w, h, rgb = cap.grab(0, 0, *size)
        picture = Image.frombytes("RGB", (w, h), bytes(rgb))
        picture.thumbnail((SIDE, SIDE))
        if os.path.isdir(path):  # a film: every picture, named by its time
            picture.save(os.path.join(path, "%.3f.jpg" % start), quality=85)
        else:
            picture.save(path + ".new", "JPEG", quality=80)
            os.replace(path + ".new", path)  # never a half-written picture
        cap.wait(0, 0, *size, 1000)
        time.sleep(max(0, EVERY_S - (time.monotonic() - start)))


def show(path):
    from PySide6 import QtCore, QtGui, QtWidgets
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setDesktopFileName("qwen-hands-view")

    class View(QtWidgets.QWidget):
        picture, seen = QtGui.QPixmap(), None

        def look(self):
            try:
                now = os.stat(path).st_mtime_ns
            except OSError:
                if self.seen or time.monotonic() - began > 15:
                    app.quit()  # the hidden desktop has ended
                return
            if now != self.seen:
                self.seen = now
                self.picture = QtGui.QPixmap(path)
                self.update()

        def paintEvent(self, _):
            p = QtGui.QPainter(self)
            p.fillRect(self.rect(), QtGui.QColor("#101014"))
            if not self.picture.isNull():
                p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
                size = self.picture.size().scaled(
                    self.size(), QtCore.Qt.KeepAspectRatio)
                box = QtCore.QRect(QtCore.QPoint(), size)
                box.moveCenter(self.rect().center())
                p.drawPixmap(box, self.picture)
    began = time.monotonic()
    view = View()
    view.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
    view.setWindowTitle("qwen-hands: hidden desktop")
    view.resize(640, 400)
    timer = QtCore.QTimer(view, interval=60, timeout=view.look)
    timer.start()
    view.show()
    return app.exec()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--camera"]:
        camera(sys.argv[2])
    else:
        sys.exit(show(sys.argv[1]))
