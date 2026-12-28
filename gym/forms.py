"""Forms of another build than trip.py's, to test on: forms.py PROGRAM LOG.

claim   a wizard: labels left of the fields, questions that bring more fields,
        two Yes/No questions on one page, a check before every next page
apply   one long page that scrolls: labels above, switches, a - 3 + counter,
        pills, a long list, everything drawn in a style of its own
router  tabs, a password, words behind the field ("2 hours"), fields that are
        greyed out until a box is ticked, a dialog when something is wrong

Each writes what it holds to LOG after every change (JOBS has what to ask for
and what must come out). Nothing leaves the PC."""
import json
import os
import re
import sys
import tempfile

_CLAIM = {"policy": "", "surname": "", "kind": "Please choose", "source": "",
          "report": "", "day": "", "cost": 0, "hurt": None, "witness": None,
          "witness_name": "", "phone": "", "call": [], "texts": False,
          "true": True, "sent": 1}
_APPLY = {"first": "", "last": "", "email": "", "country": "Austria",
          "working": False, "employer": "", "notice": "None", "years": 1,
          "languages": [], "heard": None, "message": "", "agree": True,
          "sent": 1}
_ROUTER = {"name": "Home", "password": "", "channel": "Automatic",
           "band": "Both", "guests": False, "guest_name": "",
           "guest_password": "", "hours": 2, "address": "Automatic address",
           "ip": "", "gateway": "", "night": False, "from": "22:00",
           "to": "06:00", "saved": 1}

JOBS = {
    "claim": [
        ("Report a new claim: water damage from the roof on 14.03.2026, about "
         "1200 euros. Policy number KT204518, surname Moreno. Nobody was "
         "hurt; there is a witness, Pia Lund. Phone 600 222 333, call in the "
         "evening, no text messages. Send the claim and tell me its number.",
         dict(_CLAIM, policy="KT204518", surname="Moreno", kind="Water",
              source="Roof", day="14.03.2026", cost=1200, hurt="No",
              witness="Yes", witness_name="Pia Lund", phone="600 222 333",
              call=["Evening"])),
        ("Report a new claim: a theft on 02.05.2026, police report 88-1432, "
         "about 640 euros. Policy number BZ771200, surname Okafor. Nobody was "
         "hurt and there is no witness. Phone 955 100 200, call in the "
         "morning or in the afternoon, and text messages are fine. Send the "
         "claim and tell me its number.",
         dict(_CLAIM, policy="BZ771200", surname="Okafor", kind="Theft",
              report="88-1432", day="02.05.2026", cost=640, hurt="No",
              witness="No", phone="955 100 200", call=["Afternoon", "Morning"],
              texts=True)),
        ("Report a new claim: storm damage on 21.11.2026, about 3500 euros. "
         "Policy number MR 330917, surname Hale. Somebody was hurt, and there "
         "is a witness, Tom Baker. Phone 7700 900 123, call in the morning, "
         "no text messages. Send the claim and tell me its number.",
         dict(_CLAIM, policy="MR330917", surname="Hale", kind="Storm",
              day="21.11.2026", cost=3500, hurt="Yes", witness="Yes",
              witness_name="Tom Baker", phone="7700 900 123",
              call=["Morning"]))],
    "apply": [
        ("Fill in this application for Marta Ruiz from Portugal, e-mail "
         "marta@example.com. She works at Nordwind with one month's notice, "
         "has 4 years of experience, and speaks English and Portuguese. She "
         "heard about the job from a friend. Message: I can start in June. "
         "Agree to the privacy notice, send it and tell me the reference.",
         dict(_APPLY, first="Marta", last="Ruiz", email="marta@example.com",
              country="Portugal", working=True, employer="Nordwind",
              notice="1 month", years=4, languages=["English", "Portuguese"],
              heard="A friend", message="I can start in June.")),
        ("Fill in this application for Ben Hale from Ireland, e-mail "
         "ben@example.com. He is not working at the moment, has 2 years of "
         "experience, and speaks English, French and German. He heard about "
         "the job at a job fair. No message. Agree to the privacy notice, "
         "send it and tell me the reference.",
         dict(_APPLY, first="Ben", last="Hale", email="ben@example.com",
              country="Ireland", years=2, heard="Job fair",
              languages=["English", "French", "German"])),
        ("Fill in this application for Ines Prado from Spain, e-mail "
         "ines@example.com. She works at Paper & Light with three months' "
         "notice, has 6 years of experience, and speaks Spanish. She found "
         "the job on the website. Message: Please call after five. Agree to "
         "the privacy notice, send it and tell me the reference.",
         dict(_APPLY, first="Ines", last="Prado", email="ines@example.com",
              country="Spain", working=True, employer="Paper & Light",
              notice="3 months", years=6, languages=["Spanish"],
              heard="Website", message="Please call after five."))],
    "router": [
        ("Name the Wi-Fi network Atico, with the password hollow-lime-42 and "
         "channel 6. Switch on the guest network: name Visitas, password "
         "green-door-7, off after 4 hours. Then apply the settings.",
         dict(_ROUTER, name="Atico", password="hollow-lime-42", channel="6",
              guests=True, guest_name="Visitas", guest_password="green-door-7",
              hours=4)),
        ("Give the router the fixed address 192.168.4.2 with the gateway "
         "192.168.4.1, use only the 5 GHz band, and turn on the night mode "
         "from 23:30 to 07:15. Then apply the settings.",
         dict(_ROUTER, address="Fixed address", ip="192.168.4.2",
              gateway="192.168.4.1", band="5 GHz", night=True,
              **{"from": "23:30", "to": "07:15"})),
        ("Rename the Wi-Fi network to Buhardilla and use channel 11 on the "
         "2.4 GHz band only. Switch on the guest network, name Taller, "
         "password blue-lamp-31, and leave the hours as they are. Turn on "
         "the night mode with its usual hours. Then apply the settings.",
         dict(_ROUTER, name="Buhardilla", channel="11", band="2.4 GHz",
              guests=True, guest_name="Taller", guest_password="blue-lamp-31",
              night=True))],
}


def main(program, path):
    from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
    app = W.QApplication(sys.argv[:1])
    app.setDesktopFileName("forms-" + program)
    app.setStyle("Fusion")
    win = W.QMainWindow()
    state = {}

    def put(**new):
        state.update(new)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

    def colours(window, base, text, accent, button):
        p = G.QPalette()
        for role, colour in (("Window", window), ("Base", base),
                             ("Text", text), ("WindowText", text),
                             ("ButtonText", text), ("Button", button),
                             ("Highlight", accent), ("Accent", accent)):
            p.setColor(getattr(G.QPalette, role), G.QColor(colour))
        app.setPalette(p)

    if os.environ.get("FORMS_LOOK") == "light":  # as KDE gives it at first
        colours("#f3f3f1", "#ffffff", "#1f1f1f", "#2a6a9a", "#f3f3f1")
        app.setFont(G.QFont("Noto Sans", 10))

    def words(text, size=None, bold=False):
        label = W.QLabel(text)
        f = label.font()
        if size:
            f.setPointSize(size)
        f.setBold(bold)
        label.setFont(f)
        return label

    def line(key, hint="", secret=False):
        e = W.QLineEdit()
        e.setPlaceholderText(hint)
        e.setMaximumWidth(280)
        if secret:
            e.setEchoMode(W.QLineEdit.Password)
        state.setdefault(key, "")
        e.setText(state[key])
        e.textChanged.connect(lambda t: put(**{key: t}))
        return e

    def pick(key, items):
        c = W.QComboBox()
        c.addItems(items)
        c.setMaximumWidth(240)
        state.setdefault(key, items[0])
        c.setCurrentText(state[key])
        c.currentTextChanged.connect(lambda t: put(**{key: t}))
        return c

    def tick(key, text, on=False):
        c = W.QCheckBox(text)
        state.setdefault(key, on)
        c.setChecked(on)
        c.toggled.connect(lambda v: put(**{key: v}))
        return c

    def one_of(key, names, box, then=None):
        group = W.QButtonGroup(win)
        for n in names:
            r = W.QRadioButton(n)
            r.setChecked(state.get(key) == n)
            r.toggled.connect(lambda on, n=n: on and (
                put(**{key: n}), then and then(n)))
            group.addButton(r)
            box.addWidget(r)

    def some_of(key, names, box, each=None):
        state[key] = []
        for i, n in enumerate(names):
            c = W.QCheckBox(n)
            c.toggled.connect(lambda on, n=n: put(**{key: sorted(
                state[key] + [n] if on else
                [x for x in state[key] if x != n])}))
            box.addWidget(c, *(each(i) if each else ()))

    def row(*parts):
        h = W.QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        for p in parts:
            h.addWidget(p) if isinstance(p, W.QWidget) else h.addLayout(p)
        h.addStretch()
        return h

    def claim():
        colours("#f3f3f1", "#ffffff", "#1c1c1c", "#2a6fb0", "#e6e6e3")
        win.setWindowTitle("Claims")
        body = W.QWidget()
        v = W.QVBoxLayout(body)
        v.setContentsMargins(70, 30, 70, 30)
        step, wrong = words("", 9), words("")
        wrong.setStyleSheet("color: #b3261e")
        stack = W.QStackedWidget()
        back, following = W.QPushButton("< Back"), W.QPushButton("Next >")
        checks = []
        v.addWidget(step)
        v.addWidget(stack)
        v.addWidget(wrong)
        v.addLayout(row(back, following))
        state.update(dict(_CLAIM, true=False, sent=0, call=[]))

        def page(title, check=None):
            w = W.QWidget()
            f = W.QFormLayout(w)
            f.setLabelAlignment(C.Qt.AlignRight)
            f.setHorizontalSpacing(14)
            f.setVerticalSpacing(12)
            f.addRow(words(title, 16))
            stack.addWidget(w)
            checks.append(check or (lambda: ""))
            return f

        def show(i):
            wrong.setText("")
            stack.setCurrentIndex(i)
            last = stack.count() - 1
            step.setText("" if i in (0, last) else "Step %d of 5" % i)
            back.setVisible(0 < i < last)
            following.setVisible(0 < i < last)
            following.setText("Send claim" if i == last - 1 else "Next >")
            if i == last - 1:
                summary.setText("\n".join("%s: %s" % (a, b) for a, b in (
                    ("Policy", state["policy"]), ("Damage", state["kind"]),
                    ("Day", state["day"]), ("Phone", state["phone"]))))

        def go_on():
            i = stack.currentIndex()
            problem = checks[i]()
            wrong.setText(problem)
            if problem:
                return
            if i < stack.count() - 2:
                following.setEnabled(False)
                C.QTimer.singleShot(180 + 60 * i, lambda: (
                    following.setEnabled(True), show(i + 1)))
                return
            d = W.QMessageBox(win)
            d.setWindowTitle("Claims")
            d.setText("Send this claim now?")
            yes = d.addButton("Send now", W.QMessageBox.AcceptRole)
            d.addButton("Not now", W.QMessageBox.RejectRole)

            def ended():
                if d.clickedButton() is yes:
                    put(sent=state["sent"] + 1)
                    show(stack.count() - 1)
            d.finished.connect(ended)
            d.open()
        following.clicked.connect(go_on)
        back.clicked.connect(lambda: show(stack.currentIndex() - 1))

        f = page("Your claims")
        f.addRow(words("Broken window, 3 May: paid"))
        new, paper = W.QPushButton("New claim"), W.QPushButton("Print")
        new.clicked.connect(lambda: show(1))
        f.addRow(row(new, paper))

        f = page("Your policy", lambda: "" if re.fullmatch(
            r"[A-Z]{2}\d{6}", state["policy"]) else
            "Write the policy number as on your card, for example AB123456.")
        f.addRow("Policy number:", line("policy"))
        f.addRow("Surname:", line("surname"))

        what = page("What happened?", lambda: "Please choose the kind of "
                    "damage." if state["kind"] == "Please choose" else "" if
                    re.fullmatch(r"\d\d\.\d\d\.\d{4}", state["day"]) else
                    "The day is missing or not written as DD.MM.YYYY.")
        kind = pick("kind", ["Please choose", "Water", "Fire", "Theft",
                             "Storm"])
        what.addRow("Kind of damage:", kind)
        more = {"Water": ("Where from:", pick("source", ["", "Pipe", "Roof",
                                                         "Neighbour"])),
                "Theft": ("Police report no.:", line("report"))}
        for label, w in more.values():
            what.addRow(label, w)

        def fits(now):
            for name, (_, w) in more.items():
                what.setRowVisible(w, name == now)
        kind.currentTextChanged.connect(fits)
        fits("")
        what.addRow("Day:", line("day", "DD.MM.YYYY"))
        cost = W.QSpinBox(maximum=99999, suffix=" €")
        cost.setMaximumWidth(140)
        cost.valueChanged.connect(lambda n: put(cost=n))
        what.addRow("Estimated cost:", cost)

        who = page("Other people", lambda: "" if state["hurt"] and
                   state["witness"] else "Please answer both questions.")
        for label, key, then in (
                ("Was anybody hurt?", "hurt", None),
                ("Is there a witness?", "witness",
                 lambda n: who.setRowVisible(witness, n == "Yes"))):
            h = row()
            h.setSpacing(18)
            h.takeAt(0)
            one_of(key, ["Yes", "No"], h, then)
            h.addStretch()
            who.addRow(label, h)
        witness = line("witness_name")
        who.addRow("Name of the witness:", witness)
        who.setRowVisible(witness, False)

        f = page("How we reach you")
        f.addRow("Phone:", line("phone"))
        h = W.QHBoxLayout()
        some_of("call", ["Morning", "Afternoon", "Evening"], h)
        h.addStretch()
        f.addRow("Call me in the:", h)
        f.addRow("", tick("texts", "Text messages are fine"))

        f = page("Check your claim", lambda: "" if state["true"] else
                 "Please confirm that everything is true.")
        summary = words("")
        f.addRow(summary)
        f.addRow(tick("true", "Everything above is true"))
        f = page("Thank you")
        f.addRow(words("Your claim number is C-4821.", 12))
        put()
        show(0)
        return body

    def drawn_tick():
        """The file with the white tick of apply's boxes."""
        picture = G.QPixmap(18, 18)
        picture.fill(C.Qt.transparent)
        p = G.QPainter(picture)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(G.QPen(G.QColor("#ffffff"), 2.2))
        p.drawPolyline([C.QPointF(*at) for at in ((4, 9.5), (7.5, 13),
                                                  (14, 5.5))])
        p.end()
        name = os.path.join(tempfile.gettempdir(), "qh-forms-tick.png")
        picture.save(name)
        return name

    def apply():
        colours("#eef1f6", "#ffffff", "#1d2433", "#4a5bd4", "#ffffff")
        win.setWindowTitle("Join us")
        app.setStyleSheet("""
            QLabel { color: #1d2433; background: transparent }
            QLineEdit, QPlainTextEdit, QComboBox { background: #ffffff;
                border: 1px solid #c3cad9; border-radius: 9px;
                padding: 9px 12px; font-size: 15px; color: #1d2433 }
            QLineEdit:focus, QPlainTextEdit:focus { border-color: #4a5bd4 }
            QComboBox::drop-down { border: 0; width: 30px }
            QCheckBox { font-size: 15px; spacing: 9px; color: #1d2433 }
            QCheckBox::indicator { width: 18px; height: 18px;
                border: 1px solid #8a94ab; border-radius: 5px;
                background: #ffffff }
            QCheckBox::indicator:checked { background: #4a5bd4;
                border-color: #4a5bd4; image: url(TICK) }
            QPushButton { background: #ffffff; border: 1px solid #c3cad9;
                border-radius: 16px; padding: 7px 18px; font-size: 14px;
                color: #1d2433 }
            QPushButton:checked { background: #dfe3fb;
                border: 1px solid #4a5bd4; color: #2c3aa0 }
            QPushButton#send { background: #4a5bd4; color: #ffffff;
                border-radius: 9px; padding: 12px 26px }""".replace(
                "TICK", drawn_tick()))
        state.update(dict(_APPLY, agree=False, sent=0, languages=[]))
        area = W.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(W.QFrame.NoFrame)
        body = W.QWidget()
        v = W.QVBoxLayout(body)
        v.setContentsMargins(150, 40, 150, 40)
        v.setSpacing(8)
        area.setWidget(body)

        class Switch(W.QAbstractButton):
            def __init__(self, key, then):
                super().__init__()
                self.setCheckable(True)
                self.setFixedSize(46, 26)
                self.toggled.connect(lambda on: (put(**{key: on}), then(on)))

            def paintEvent(self, _):
                p = G.QPainter(self)
                p.setRenderHint(G.QPainter.Antialiasing)
                p.setPen(C.Qt.NoPen)
                on = self.isChecked()
                p.setBrush(G.QColor("#4a5bd4" if on else "#aab2c5"))
                p.drawRoundedRect(self.rect(), 13, 13)
                p.setBrush(G.QColor("#ffffff"))
                p.drawEllipse(23 if on else 3, 3, 20, 20)

        def field(label, w, wide=460):
            box = W.QWidget()
            b = W.QVBoxLayout(box)
            b.setContentsMargins(0, 12, 0, 12)
            b.setSpacing(5)
            top = words(label)
            top.setStyleSheet("font-size: 14px")
            b.addWidget(top)
            w.setMaximumWidth(wide)
            b.addWidget(w)
            box.wrong = words("")
            box.wrong.setStyleSheet("font-size: 13px; color: #c02a2a")
            box.wrong.hide()
            b.addWidget(box.wrong)
            v.addWidget(box)
            return box

        def part(title):
            v.addSpacing(76)
            v.addWidget(words(title, 15, True))
        v.addWidget(words("Join us", 22, True))
        banner = words("")
        banner.setStyleSheet("color: #c02a2a; font-size: 15px")
        v.addWidget(banner)
        part("About you")
        must = {"first": field("First name *", line("first")),
                "last": field("Last name *", line("last")),
                "email": field("E-mail *", line("email"))}
        field("Country", pick("country", [
            "Austria", "Belgium", "Bulgaria", "Croatia", "Cyprus", "Denmark",
            "Estonia", "Finland", "France", "Germany", "Greece", "Hungary",
            "Iceland", "Ireland", "Italy", "Latvia", "Lithuania", "Malta",
            "Netherlands", "Norway", "Poland", "Portugal", "Romania",
            "Slovakia", "Slovenia", "Spain", "Sweden", "Switzerland"]), 300)
        part("Your work")
        hidden = []
        switch = Switch("working", lambda on: [
            w.setVisible(on) for w in hidden])
        v.addLayout(row(words("I have a job at the moment"), switch))
        hidden += [field("Employer", line("employer")),
                   field("Notice period", pick("notice", [
                       "None", "1 month", "2 months", "3 months"]), 240)]
        for w in hidden:
            w.hide()
        less, more = W.QPushButton("−"), W.QPushButton("+")
        count = words(str(state["years"]), 12)

        def add(n):
            put(years=max(0, state["years"] + n))
            count.setText(str(state["years"]))
        less.clicked.connect(lambda: add(-1))
        more.clicked.connect(lambda: add(1))
        for b in (less, more):
            b.setFixedWidth(46)
        count.setFixedWidth(34)
        count.setAlignment(C.Qt.AlignCenter)
        v.addSpacing(8)
        v.addWidget(words("Years of experience"))
        v.addLayout(row(less, count, more))
        v.addSpacing(8)
        v.addWidget(words("Languages"))
        grid = W.QGridLayout()
        some_of("languages", ["English", "French", "German", "Portuguese",
                              "Spanish"], grid, lambda i: (i // 2, i % 2))
        grid.setColumnStretch(2, 1)
        grid.setHorizontalSpacing(60)
        v.addLayout(grid)
        part("Last questions")
        v.addWidget(words("How did you hear about us?"))
        pills, group = W.QHBoxLayout(), W.QButtonGroup(win)
        for n in ("A friend", "Website", "Job fair", "Other"):
            b = W.QPushButton(n)
            b.setCheckable(True)
            b.clicked.connect(lambda _=0, n=n: put(heard=n))
            group.addButton(b)
            pills.addWidget(b)
        pills.addStretch()
        v.addLayout(pills)
        text = W.QPlainTextEdit()
        text.setFixedHeight(110)
        text.textChanged.connect(lambda: put(message=text.toPlainText()))
        field("Message (optional)", text, 620)
        v.addWidget(tick("agree", "I agree to the privacy notice"))
        v.addSpacing(18)
        send = W.QPushButton("Send application")
        send.setObjectName("send")

        def sending():
            bad = {k: "Please fill this in." for k in must if not state[k]}
            if state["email"] and "@" not in state["email"]:
                bad["email"] = "This is not an e-mail address."
            for k, box in must.items():
                box.wrong.setText(bad.get(k, ""))
                box.wrong.setVisible(k in bad)
            if not state["agree"]:
                bad["agree"] = 1
            if bad:
                banner.setText("The application was not sent: %d thing%s "
                               "missing or wrong." % (
                                   len(bad), " is" if len(bad) == 1 else
                                   "s are"))
                area.verticalScrollBar().setValue(0)
                return
            put(sent=state["sent"] + 1)
            end = words("Application sent. Your reference is QX-7730.", 15)
            end.setAlignment(C.Qt.AlignCenter)
            win.setCentralWidget(end)
        send.clicked.connect(sending)
        v.addLayout(row(send))
        v.addStretch()
        put()
        return area

    def router():
        colours("#2b2b30", "#1f1f23", "#e8e8ea", "#d08a2e", "#3a3a41")
        f = app.font()
        f.setPointSize(12)
        app.setFont(f)
        win.setWindowTitle("Router")
        state.update(dict(_ROUTER, saved=0))
        body = W.QWidget()
        v = W.QVBoxLayout(body)
        tabs = W.QTabWidget()
        v.addWidget(tabs)

        def tab(name):
            w = W.QWidget()
            g = W.QGridLayout(w)
            g.setContentsMargins(28, 28, 28, 28)
            g.setVerticalSpacing(16)
            g.setHorizontalSpacing(24)
            g.setColumnStretch(3, 1)
            g.setRowStretch(20, 1)
            tabs.addTab(w, name)
            return g

        def put_in(g, *rows):
            for i, parts in enumerate(rows):
                for j, p in enumerate(parts):
                    if p is not None:
                        g.addWidget(W.QLabel(p) if isinstance(p, str) else p,
                                    i, j)
        g = tab("Wi-Fi")
        band = W.QGroupBox("Band")
        one_of("band", ["2.4 GHz", "5 GHz", "Both"], W.QVBoxLayout(band))
        put_in(g, ("Name of the network", line("name")),
               ("Password", line("password", secret=True)),
               ("Channel", pick("channel", ["Automatic", "1", "6", "11"])),
               (None, band))
        g = tab("Guests")
        on = tick("guests", "Guest network")
        hours = W.QSpinBox(minimum=1, maximum=24, value=2)
        hours.valueChanged.connect(lambda n: put(hours=n))
        parts = (line("guest_name"), line("guest_password", secret=True),
                 hours)
        put_in(g, (on,), ("Name for guests", parts[0]),
               ("Password for guests", parts[1]),
               ("Switch off after", parts[2], "hours"))
        for p in parts:
            p.setEnabled(False)
            on.toggled.connect(p.setEnabled)
        g = tab("Internet")
        kinds = W.QWidget()
        fixed = [W.QLabel("IP address"), line("ip"), W.QLabel("Gateway"),
                 line("gateway")]
        box = W.QVBoxLayout(kinds)
        box.setContentsMargins(0, 0, 0, 0)
        one_of("address", ["Automatic address", "Fixed address"], box,
               lambda n: [w.setVisible(n == "Fixed address") for w in fixed])
        put_in(g, (kinds,), fixed[:2], fixed[2:])
        for w in fixed:
            w.hide()
        g = tab("Times")
        night = tick("night", "")
        put_in(g, ("Night mode", night), ("From", line("from")),
               ("To", line("to")))
        said = W.QLabel("")
        cancel, use = W.QPushButton("Cancel"), W.QPushButton("Apply")

        def save():
            short = [n for n in ("password", "guest_password")
                     if 0 < len(state[n]) < 8]
            if short:
                d = W.QMessageBox(win)
                d.setWindowTitle("Router")
                d.setText("A password needs at least 8 characters.")
                d.addButton("OK", W.QMessageBox.AcceptRole)
                d.open()
                return
            put(saved=state["saved"] + 1)
            said.setText("The settings are saved.")
        use.clicked.connect(save)
        v.addWidget(said)
        h = W.QHBoxLayout()
        h.addStretch()
        h.addWidget(cancel)
        h.addWidget(use)
        v.addLayout(h)
        put()
        return body

    win.resize(940, 700)
    win.setCentralWidget({"claim": claim, "apply": apply,
                          "router": router}[program]())
    win.show()
    C.QTimer.singleShot(600000, app.quit)
    app.exec()


if __name__ == "__main__":
    main(*sys.argv[1:3])
