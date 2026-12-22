"""A pretend trip booking with seven screens and a dialog, to test hands on:
trip.py LOG [SEED]. It writes what happens, with times, to LOG; SEED moves
things around. Pages take 0.25 to 0.6 s to load. Nothing leaves the PC."""
import json, random, sys, time
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
LOG, SEED = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1
rnd = random.Random(SEED); T0 = time.time()
def log(kind, **k):
    with open(LOG, "a") as f: f.write(json.dumps(dict(k, t=round(time.time(), 3), kind=kind)) + "\n")
app = W.QApplication(sys.argv[:1]); app.setDesktopFileName("qh-trip"); app.setApplicationName("Trip planner")
win = W.QMainWindow(); win.setWindowTitle("Trip planner"); win.resize(900, 680)
stack = W.QStackedWidget(); win.setCentralWidget(stack); data = {}
def page(title, build, go=None, label="Continue"):
    w = W.QWidget(); v = W.QVBoxLayout(w); v.setContentsMargins(rnd.randint(24, 110), 24, rnd.randint(24, 110), 24)
    h = W.QLabel(title); f = h.font(); f.setPointSize(18); h.setFont(f); v.addWidget(h); v.addSpacing(rnd.randint(6, 50))
    build(v); v.addStretch()
    if go:
        row = W.QHBoxLayout(); back = W.QPushButton("Back"); nxt = W.QPushButton(label); row.addStretch(); row.addWidget(back); row.addWidget(nxt); row.addSpacing(rnd.randint(0, 200)); v.addLayout(row)
        back.clicked.connect(lambda: show(stack.currentIndex() - 1)); nxt.clicked.connect(go)
    stack.addWidget(w); return w
def show(i):
    log("leave", page=stack.currentIndex(), data=data)
    busy.setText("Loading…"); stack.setCurrentWidget(busy); C.QTimer.singleShot(rnd.randint(250, 600), lambda: (stack.setCurrentIndex(i), log("page", page=i)))
def field(v, label, key, value=""):
    v.addWidget(W.QLabel(label)); e = W.QLineEdit(value); e.setMaximumWidth(360); v.addWidget(e); e.textChanged.connect(lambda t: data.__setitem__(key, t)); return e
def radios(v, key, names):
    g = W.QButtonGroup(win)
    for n in names:
        r = W.QRadioButton(n); g.addButton(r); v.addWidget(r); r.toggled.connect(lambda on, n=n: on and data.__setitem__(key, n))
def check(v, key, name):
    c = W.QCheckBox(name); v.addWidget(c); c.toggled.connect(lambda on: data.__setitem__(key, on))
def p0(v):
    l = W.QListWidget(); l.addItems(["Porto, 12 March", "Seville, 2 May", "Paris, 9 July"]); l.setMaximumHeight(140); v.addWidget(l)
    b = W.QPushButton("New trip"); b.setMaximumWidth(160); v.addWidget(b); b.clicked.connect(lambda: show(1)); v.addWidget(W.QPushButton("Import from file…", maximumWidth=160))
def p1(v): radios(v, "kind", ["Round trip", "One way"]); field(v, "From", "from"); field(v, "To", "to")
def p2(v):
    for label, key, val in (("Adults", "adults", 1), ("Children", "children", 0)):
        v.addWidget(W.QLabel(label)); s = W.QSpinBox(); s.setValue(val); s.setMaximumWidth(120); data[key] = val; v.addWidget(s); s.valueChanged.connect(lambda x, key=key: data.__setitem__(key, x))
    check(v, "luggage", "Extra luggage"); check(v, "bike", "Bring a bicycle")
def p3(v):
    v.addWidget(W.QLabel("Seat")); radios(v, "seat", ["No preference", "Window seat", "Aisle seat"]); v.addWidget(W.QLabel("Meal"))
    c = W.QComboBox(); c.addItems(["Standard", "Vegetarian", "Vegan", "No meal"]); c.setMaximumWidth(220); data["meal"] = "Standard"; v.addWidget(c); c.currentTextChanged.connect(lambda t: data.__setitem__("meal", t))
def p4(v): field(v, "Full name", "name"); field(v, "E-mail", "email"); field(v, "Phone (optional)", "phone")
def p5(v): radios(v, "pay", ["Pay now by card", "Pay later at the station"]); check(v, "terms", "I accept the terms of travel")
def done():
    if not data.get("terms"):
        W.QMessageBox.warning(win, "Trip planner", "Please accept the terms of travel first."); return
    box = W.QMessageBox(win); box.setWindowTitle("Book this trip?"); box.setText("Book this trip to %s?" % data.get("to", "?")); yes = box.addButton("Book it", W.QMessageBox.AcceptRole); box.addButton("Not yet", W.QMessageBox.RejectRole); box.exec()
    if box.clickedButton() is yes:
        code = "".join(rnd.choice("ABCDEFGHJKLMNPRSTUVWXYZ23456789") for _ in range(6)); result.setText("Your trip is booked.\n\nBooking code: " + code); show(6); log("done", code=code, data=data)
page("Your trips", p0); page("Where to?", p1, lambda: show(2)); page("Who is travelling?", p2, lambda: show(3)); page("Seat and meal", p3, lambda: show(4)); page("Contact details", p4, lambda: show(5)); page("Payment", p5, done, "Confirm booking")
fin = W.QWidget(); fv = W.QVBoxLayout(fin); result = W.QLabel(""); f = result.font(); f.setPointSize(16); result.setFont(f); fv.addWidget(result); stack.addWidget(fin)
busy = W.QLabel("Loading…", alignment=C.Qt.AlignCenter); stack.addWidget(busy)
win.show(); log("open", pid=app.applicationPid()); C.QTimer.singleShot(600000, app.quit); app.exec(); log("closed")
