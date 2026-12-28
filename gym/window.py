#!/usr/bin/env python3
"""A window for tests: window.py TITLE LOG [KIND]. It writes down every press,
key, menu and change it gets, with the time, so that a test can tell what
landed where. Nothing leaves it.

KIND: form; list, with a long text; deaf, a form that gives the first click
on City to nobody when something was typed into Name, as it is when a list of
suggestions opens just then."""
import json
import sys
import time


def main(title, path, kind="form"):
    from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
    app = W.QApplication(sys.argv[:1])
    app.setDesktopFileName("lab-" + title.lower().replace(" ", "-"))
    out = open(path, "a", buffering=1, encoding="utf-8")

    def note(what, **more):
        out.write(json.dumps(dict(more, t=time.monotonic(), kind=what)) + "\n")

    class All(C.QObject):
        painted, deaf = False, kind == "deaf"

        def eventFilter(self, it, e):
            t = e.type()
            if self.deaf and t == C.QEvent.MouseButtonPress and state.get(
                    "name") and isinstance(it, G.QWindow):
                city = win.findChild(W.QLineEdit, "City")
                if city.rect().contains(city.mapFrom(
                        win, e.position().toPoint())):
                    self.deaf = False
                    note("deaf")
                    return True
            if t in (C.QEvent.MouseButtonPress, C.QEvent.MouseButtonRelease) \
                    and isinstance(it, G.QWindow):
                p = e.position()
                note("press" if t == C.QEvent.MouseButtonPress else "release",
                     x=int(p.x()), y=int(p.y()), button=e.button().value)
            elif t == C.QEvent.KeyPress and isinstance(it, G.QWindow):
                note("key", key=int(e.key()), text=e.text())
            elif t == C.QEvent.Wheel and isinstance(it, G.QWindow):
                note("wheel", by=e.angleDelta().y())
            elif t in (C.QEvent.WindowActivate, C.QEvent.WindowDeactivate) \
                    and it is win:
                note("front" if t == C.QEvent.WindowActivate else "back")
            elif t == C.QEvent.Paint and it is win and not self.painted:
                self.painted = True
                C.QTimer.singleShot(50, lambda: note("paint"))
            return False
    win = W.QMainWindow()
    win.setWindowTitle(title)
    state = {"saved": 0, "deleted": 0, "page": 1, "picked": []}

    def put(**new):
        state.update(new)
        note("state", state=state)

    bar = win.menuBar()
    for name, entries in (("File", ("New", "Open recent", "Print")),
                          ("View", ("Zoom in", "Zoom out", "Full page"))):
        menu = bar.addMenu(name)
        for entry in entries:
            menu.addAction(entry, lambda e=entry: put(
                picked=state["picked"] + [e]))
        menu.aboutToShow.connect(lambda n=name: note("menu", name=n, open=1))
        menu.aboutToHide.connect(lambda n=name: note("menu", name=n, open=0))
    box = W.QWidget()
    win.setCentralWidget(box)
    v = W.QVBoxLayout(box)
    v.setContentsMargins(24, 16, 24, 16)
    v.setSpacing(12)
    pages = W.QStackedWidget()
    v.addWidget(pages)

    def page(n):
        w = W.QWidget()
        rows = W.QVBoxLayout(w)
        head = W.QLabel("%s, page %d" % (title, n))
        font = head.font()
        font.setPointSize(16)
        head.setFont(font)
        rows.addWidget(head)
        if n == 1:
            for name in ("Name", "City"):
                h = W.QHBoxLayout()
                label = W.QLabel(name)
                label.setFixedWidth(70)
                field = W.QLineEdit(objectName=name)
                field.textChanged.connect(
                    lambda text, k=name.lower(): put(**{k: text}))
                h.addWidget(label)
                h.addWidget(field)
                rows.addLayout(h)
        else:
            for i in range(9):
                rows.addWidget(W.QLabel("Line %d of page %d: %s" % (
                    i + 1, n, "bread, milk and a ticket to the coast " * 2)))
        rows.addStretch()
        return w
    for n in range(1, 5):
        pages.addWidget(page(n))
    if kind == "list":
        text = W.QPlainTextEdit("\n".join(
            "%d. a line to scroll past" % n for n in range(1, 200)))
        text.setReadOnly(True)
        v.addWidget(text)
    else:
        text = W.QPlainTextEdit()
        text.setPlaceholderText("Write something")
        text.setFixedHeight(90)
        text.textChanged.connect(lambda: put(notes=text.toPlainText()))
        v.addWidget(text)

    def go(by):
        n = max(1, min(4, state["page"] + by))
        pages.setCurrentIndex(n - 1)
        put(page=n)
    h = W.QHBoxLayout()
    for name, what in (("Back", lambda: go(-1)), ("Next", lambda: go(1)),
                       ("Delete", lambda: put(deleted=state["deleted"] + 1)),
                       ("Save", lambda: put(saved=state["saved"] + 1))):
        b = W.QPushButton(name)
        b.clicked.connect(what)
        h.addWidget(b)
    v.addLayout(h)
    watch = All()
    app.installEventFilter(watch)
    win.show()
    put()
    app.exec()


if __name__ == "__main__":
    main(*sys.argv[1:])
