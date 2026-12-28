"""suggest.py KIND OUT.json: a search for flights whose fields From and To
offer suggestions while one types. OUT.json holds what "Search" was given.

below   the fields stand one below the other: a list covers the next field
beside  From and To stand side by side: a list covers what is below them
late    like below, but a list comes a moment after the last key, as one that
        is asked from a server
must    like below, and a field is emptied when it is left without a choice
hint    no suggestions, but To has a list with what was typed in it before,
        and two lines of help lie under it while it is used
"""

import json
import sys

from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

CITIES = ["Lisbon (LIS)", "London Gatwick (LGW)", "London Heathrow (LHR)",
          "Madrid Barajas (MAD)", "Madrid Torrejon (TOJ)", "Malaga (AGP)",
          "Oslo (OSL)", "Palma (PMI)", "Porto (OPO)"]
LATE_MS = 250


class Late(W.QLineEdit):
    """Asks for its suggestions when the last key was a moment ago."""

    def __init__(self, completer):
        super().__init__()
        self.own, self.clock = completer, C.QTimer(self, singleShot=True)
        completer.setWidget(self)
        completer.activated.connect(self.setText)
        self.clock.timeout.connect(self.offer)
        self.textEdited.connect(lambda _: self.clock.start(LATE_MS))

    def offer(self):
        if self.hasFocus():
            self.own.setCompletionPrefix(self.text())
            self.own.complete()


class Help(C.QObject):
    """Tells what is wanted when a field gets the keyboard, over what is
    below it."""

    def __init__(self, field, text):
        super().__init__(field)
        self.field, self.text, self.label = field, text, None
        field.installEventFilter(self)

    def eventFilter(self, _, event):
        if event.type() == C.QEvent.FocusIn:
            window = self.field.window()
            if self.label is None:
                self.label = W.QLabel(self.text, window)
                self.label.setStyleSheet(
                    "background: #ffffdc; color: #222;"
                    "border: 1px solid #999; padding: 3px")
            self.label.adjustSize()
            self.label.move(self.field.mapTo(window, C.QPoint(
                0, self.field.height() + 1)))
            self.label.show()
            self.label.raise_()
        elif event.type() == C.QEvent.FocusOut and self.label:
            self.label.hide()
        return False


class Search(W.QWidget):
    def __init__(self, kind, out):
        super().__init__()
        self.kind, self.out, self.fields = kind, out, {}
        self.setWindowTitle("Flights")
        self.resize(640, 420)
        page = W.QVBoxLayout(self)
        page.addWidget(W.QLabel("Where do you want to go?"))
        form = W.QFormLayout()
        row = W.QHBoxLayout()
        for name in ("From", "To", "Passenger", "E-mail"):
            field = self.fields[name] = self.field(name)
            if kind == "beside" and name in ("From", "To"):
                row.addWidget(W.QLabel(name))
                row.addWidget(field)
                if name == "To":
                    form.addRow(row)
            else:
                form.addRow(name, field)
        self.direct = W.QCheckBox("Direct flights only")
        form.addRow(self.direct)
        page.addLayout(form)
        self.said = W.QLabel("")
        page.addWidget(self.said)
        go = W.QPushButton("Search")
        go.clicked.connect(self.search)
        page.addWidget(go)
        page.addStretch()

    def field(self, name):
        if self.kind == "hint":
            field = W.QLineEdit()
            if name == "To":
                field = W.QComboBox()
                field.setEditable(True)
                field.addItems(["Vienna", "Zurich"])
                field.setCompleter(None)
                field.setSizePolicy(W.QSizePolicy.Expanding,
                                    W.QSizePolicy.Fixed)
                field.text = field.currentText
                Help(field, "Where you get off,\nas it is on the map")
            return field
        if name not in ("From", "To"):
            return W.QLineEdit()
        some = W.QCompleter(CITIES, self)
        some.setCaseSensitivity(C.Qt.CaseInsensitive)
        some.setFilterMode(C.Qt.MatchContains)
        if self.kind == "late":
            return Late(some)
        field = W.QLineEdit()
        field.setCompleter(some)
        if self.kind == "must":
            field.editingFinished.connect(
                lambda: field.text() in CITIES or field.clear())
        return field

    def search(self):
        with open(self.out, "w", encoding="utf-8") as f:
            json.dump(dict({n: x.text() for n, x in self.fields.items()},
                           direct=self.direct.isChecked()), f)
        self.said.setText("12 flights found")


if __name__ == "__main__":
    app = W.QApplication([])
    app.setDesktopFileName("suggest")
    window = Search(*sys.argv[1:3])
    window.show()
    app.exec()
