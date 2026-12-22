"""Everyday programs to test speed and accuracy on: office.py TASK LOG. Each
writes what it holds to LOG after every change, so the result can be checked
(TASKS has what to ask for and what must come out). Nothing leaves the PC."""
import json
import random
import sys

TASKS = {
    "settings": (
        "Turn on the dark theme, set the language to Portuguese, turn off "
        "location sharing, set the update channel to Beta, and save.",
        {"theme": "Dark", "language": "Portuguese", "location": False,
         "channel": "Beta", "autostart": False, "sounds": True,
         "crash": False, "history": True, "badges": True, "digest": "Weekly",
         "saved": 1}),
    "contacts": (
        "Add these three contacts: Marta Ruiz, phone 600 111 222, city Leon; "
        "Tom Baker, phone 7700 900 123, city Bristol; Ines Prado, phone "
        "912 345 678, city Porto.",
        {"contacts": [["Ines Prado", "912 345 678", "Porto"],
                      ["Marta Ruiz", "600 111 222", "Leon"],
                      ["Tom Baker", "7700 900 123", "Bristol"]]}),
    "inbox": (
        "Archive the three messages from Nordwind and delete the one from "
        "Lucky Prize. Leave all the others.",
        {"archived": [1, 4, 6], "deleted": [3], "opened": []}),
    "shop": (
        "Allow only the necessary cookies. Buy one desk lamp and one "
        "notebook, use the coupon SPRING10, and place the order.",
        {"cookies": "necessary", "basket": ["Desk lamp", "Notebook"],
         "coupon": "SPRING10", "ordered": 1}),
}


def main(task, path):
    from PySide6 import QtCore as C, QtWidgets as W
    app = W.QApplication(sys.argv[:1])
    app.setDesktopFileName("office-" + task)
    win = W.QMainWindow()
    win.resize(940, 700)
    state, rnd = {}, random.Random(5)

    def put(**new):
        state.update(new)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

    def title(v, text):
        label = W.QLabel(text)
        font = label.font()
        font.setPointSize(17)
        label.setFont(font)
        v.addWidget(label)

    def button(text, what, width=150):
        b = W.QPushButton(text)
        b.setFixedWidth(width)
        b.clicked.connect(what)
        return b

    def later(what):
        C.QTimer.singleShot(rnd.randint(250, 650), what)

    def settings():
        win.setWindowTitle("Settings")
        box = W.QWidget()
        h = W.QHBoxLayout(box)
        pages, stack = W.QListWidget(), W.QStackedWidget()
        pages.setFixedWidth(200)
        h.addWidget(pages)
        right = W.QVBoxLayout()
        right.addWidget(stack)
        h.addLayout(right)

        def page(name, *rows):
            pages.addItem(name)
            w = W.QWidget()
            v = W.QVBoxLayout(w)
            title(v, name)
            for label, key, value in rows:
                if isinstance(value, bool):
                    c = W.QCheckBox(label)
                    c.setChecked(value)
                    c.toggled.connect(lambda on, k=key: put(**{k: on}))
                    v.addWidget(c)
                    state[key] = value
                else:
                    v.addWidget(W.QLabel(label))
                    c = W.QComboBox()
                    c.setMaximumWidth(260)
                    c.addItems(value)
                    c.currentTextChanged.connect(
                        lambda t, k=key: put(**{k: t}))
                    v.addWidget(c)
                    state[key] = value[0]
            v.addStretch()
            stack.addWidget(w)
        page("General", ("Start when I log in", "autostart", False),
             ("Language", "language", ["English", "German", "Portuguese",
                                       "Spanish"]))
        page("Appearance", ("Theme", "theme", ["Light", "Dark", "System"]),
             ("Play sounds", "sounds", True))
        page("Privacy", ("Send crash reports", "crash", False),
             ("Share my location", "location", True),
             ("Keep the search history", "history", True))
        page("Notifications", ("Show badges", "badges", True),
             ("Summary by e-mail", "digest", ["Weekly", "Daily", "Never"]))
        page("Updates", ("Update channel", "channel", ["Stable", "Beta",
                                                       "Nightly"]))
        pages.currentRowChanged.connect(stack.setCurrentIndex)
        pages.setCurrentRow(0)
        row = W.QHBoxLayout()
        row.addStretch()
        row.addWidget(button("Cancel", lambda: None, 110))
        row.addWidget(button("Save", lambda: (put(
            saved=state["saved"] + 1), note.setText("Settings saved.")), 110))
        note = W.QLabel("")
        right.addWidget(note)
        right.addLayout(row)
        put(saved=0)
        return box

    def contacts():
        win.setWindowTitle("Contacts")
        box = W.QWidget()
        v = W.QVBoxLayout(box)
        title(v, "Contacts")
        table = W.QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Name", "Phone", "City"])
        table.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        table.setEditTriggers(W.QTableWidget.NoEditTriggers)

        def new():
            d = W.QDialog(win)
            d.setWindowTitle("New contact")
            d.resize(420, 300)
            f = W.QVBoxLayout(d)
            edits = []
            for label in ("Name", "Phone", "City"):
                f.addWidget(W.QLabel(label))
                edits.append(W.QLineEdit())
                f.addWidget(edits[-1])

            def save():
                got = [e.text() for e in edits]
                row = table.rowCount()
                table.insertRow(row)
                for i, t in enumerate(got):
                    table.setItem(row, i, W.QTableWidgetItem(t))
                put(contacts=sorted(state["contacts"] + [got]))
                d.accept()
            row = W.QHBoxLayout()
            row.addStretch()
            row.addWidget(button("Cancel", d.reject, 100))
            row.addWidget(button("Save", save, 100))
            f.addLayout(row)
            d.open()
        v.addWidget(button("New contact", new))
        v.addWidget(table)
        put(contacts=[])
        return box

    def inbox():
        win.setWindowTitle("Inbox")
        box = W.QWidget()
        v = W.QVBoxLayout(box)
        title(v, "Inbox")
        put(archived=[], deleted=[], opened=[])
        mails = (("Anna Keller", "Lunch on Thursday?"),
                 ("Nordwind", "Your invoice for March"),
                 ("City Library", "Two books are due"),
                 ("Lucky Prize", "You have won!"),
                 ("Nordwind", "Your invoice for April"),
                 ("Paul Meyer", "Photos from the trip"),
                 ("Nordwind", "New prices from June"),
                 ("North Wind Sailing", "Course starts on Monday"),
                 ("Anna Keller", "Re: Lunch on Thursday?"))
        for i, (who, what) in enumerate(mails):
            line = W.QWidget()
            h = W.QHBoxLayout(line)
            h.setContentsMargins(0, 2, 0, 2)
            name = W.QLabel(who)
            name.setFixedWidth(190)
            h.addWidget(name)
            h.addWidget(W.QLabel(what), 1)

            def act(where, i=i, line=line):
                put(**{where: sorted(state[where] + [i])})
                if where != "opened":
                    line.hide()  # the rows below move up
            for text, where in (("Open", "opened"), ("Archive", "archived"),
                                ("Delete", "deleted")):
                h.addWidget(button(text, lambda _=0, w=where, a=act: a(w), 90))
            v.addWidget(line)
        v.addStretch()
        return box

    def shop():
        win.setWindowTitle("Paper & Light")
        stack = W.QStackedWidget()
        put(cookies=None, basket=[], coupon="", ordered=0)
        goods = W.QWidget()
        g = W.QGridLayout(goods)
        for i, (name, price) in enumerate((
                ("Desk lamp", 34), ("Floor lamp", 89), ("Pencil case", 9),
                ("Notebook", 6), ("Notebook, lined", 7), ("Paper clips", 2),
                ("Desk pad", 19), ("Lamp shade", 15), ("Fountain pen", 48))):
            card = W.QVBoxLayout()
            card.addWidget(W.QLabel(name))
            card.addWidget(W.QLabel("%d €" % price))

            def add(_=0, name=name):
                put(basket=sorted(state["basket"] + [name]))
                go.setText("Basket (%d)" % len(state["basket"]))
            card.addWidget(button("Add to basket", add))
            g.addLayout(card, i // 3, i % 3)

        def basket():
            stack.setCurrentIndex(2)
            later(lambda: (listed.setText("\n".join(state["basket"])),
                           stack.setCurrentIndex(1)))
        go = button("Basket (0)", basket)
        g.addWidget(go, 3, 2)
        stack.addWidget(goods)
        page = W.QWidget()
        v = W.QVBoxLayout(page)
        title(v, "Your basket")
        listed = W.QLabel("")
        v.addWidget(listed)
        v.addWidget(W.QLabel("Coupon"))
        code = W.QLineEdit()
        code.setMaximumWidth(240)
        v.addWidget(code)
        said = W.QLabel("")
        v.addWidget(button("Apply", lambda: later(lambda: (
            put(coupon=code.text()), said.setText("Coupon added: 10 % off")))))
        v.addWidget(said)

        def order():
            d = W.QMessageBox(win)
            d.setWindowTitle("Place the order?")
            d.setText("You buy %d things." % len(state["basket"]))
            yes = d.addButton("Yes, buy", W.QMessageBox.AcceptRole)
            d.addButton("Go back", W.QMessageBox.RejectRole)

            def ended():
                if d.clickedButton() is yes:
                    put(ordered=state["ordered"] + 1)
                    listed.setText("Thank you. Your order is on its way.")
            d.finished.connect(ended)
            d.open()
        v.addStretch()
        v.addWidget(button("Place order", order))
        stack.addWidget(page)
        stack.addWidget(W.QLabel("Loading…", alignment=C.Qt.AlignCenter))

        def ask():
            d = W.QMessageBox(win)
            d.setWindowTitle("Cookies")
            d.setText("We use cookies to make the shop better.")
            every = d.addButton("Accept all", W.QMessageBox.AcceptRole)
            d.addButton("Only necessary", W.QMessageBox.RejectRole)
            d.finished.connect(lambda: put(
                cookies="all" if d.clickedButton() is every else "necessary"))
            d.open()
        C.QTimer.singleShot(150, ask)
        return stack

    win.setCentralWidget({"settings": settings, "contacts": contacts,
                          "inbox": inbox, "shop": shop}[task]())
    win.show()
    C.QTimer.singleShot(600000, app.quit)
    app.exec()


if __name__ == "__main__":
    main(*sys.argv[1:3])
