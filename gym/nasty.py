"""Windows made to trick a plan: nasty.py LOG CASE. Every button that is
pressed goes to LOG, one JSON line each."""
import json, sys, time
from PySide6 import QtCore as C, QtWidgets as W
LOG, CASE = sys.argv[1:3]
def log(what): open(LOG, "a").write(json.dumps([round(time.time(), 2), what]) + "\n")
app = W.QApplication([]); win = W.QMainWindow(); win.setWindowTitle("Nasty"); body = W.QWidget(); v = W.QVBoxLayout(body); win.setCentralWidget(body); after = C.QTimer.singleShot
def button(text, go=None, box=None, on=True):
    b = W.QPushButton(text); b.setMaximumWidth(260); b.setEnabled(on); (box or v).addWidget(b); b.clicked.connect(lambda: (log(text), go and go())); return b
def clear():
    while v.count():
        i = v.takeAt(0); i.widget() and i.widget().deleteLater()
def label(t): l = W.QLabel(t); v.addWidget(l); return l
def other(title, *names):
    d = W.QDialog(); d.setProperty("app", "chat-app"); d.setWindowTitle(title); l = W.QVBoxLayout(d); l.addWidget(W.QLabel(title)); [button(n, d.close, l) for n in names]; d.show(); app.d = d
def pages(n=[1]):
    clear(); label("Page %d of 4" % n[0]); k = n[0]
    def go():
        n[0] += 1
        if CASE == "spinner": label("Please wait…"); after(1800, pages)
        elif CASE == "nothing": n[0] -= 1
        elif CASE == "grey": app.b.setEnabled(False); after(1500, pages)
        else: after(900, pages)
    app.b = button("Next (%d)" % k if CASE == "x" else "Next", lambda: (log("page %d" % k), go()))
if CASE in ("late", "spinner", "nothing", "grey"): pages()
elif CASE == "dontsave": label("Close without saving?"); button("Don't save"); button("Cancel subscription"); button("Step")
elif CASE == "greysave": label("Save changes?"); button("Don't save"); button("Save", on=False)
elif CASE == "intruder": label("Checkout"); button("Pay", lambda: after(300, lambda: other("Incoming call", "OK", "Decline"))); button("Back")
elif CASE == "late_intruder": label("Checkout"); button("Pay", lambda: (label("Thank you"), button("OK"), after(40, lambda: other("Incoming call", "OK", "Decline"))))
elif CASE == "dimmed":
    def busy():
        o = W.QLabel("Please wait", body); o.setAlignment(C.Qt.AlignCenter); o.setStyleSheet("background: rgba(0,0,0,110); color: white"); o.setAttribute(C.Qt.WA_TransparentForMouseEvents); o.setGeometry(body.rect()); o.show()
    label("Order 17"); label("Total: 20 euros"); button("Pay", busy); button("Back")
elif CASE == "counter":
    c = label("Tickets: 0"); n = [0]; button("Add one", lambda: (n.__setitem__(0, n[0] + 1), c.setText("Tickets: %d" % n[0])))
elif CASE == "photos":
    c = W.QLabel(); c.setFixedSize(900, 700); v.addWidget(c); n = [0]; label("Gallery")
    def show(): n[0] += 1; c.setStyleSheet("background: hsv(%d, 160, 160)" % (n[0] * 70 % 360))
    show(); button("Next", lambda: (log("photo %d" % n[0]), after(700, show)))
elif CASE == "typing":
    label("Note"); e = W.QLineEdit(); e.setMaximumWidth(700); v.addWidget(e); seen = []
    def pop():
        d = W.QDialog(); d.setProperty("app", "polkit"); d.setWindowTitle("Password needed"); l = W.QVBoxLayout(d); l.addWidget(W.QLabel("Password")); p = W.QLineEdit(); l.addWidget(p); p.textChanged.connect(lambda t: log("in the password box: %d" % len(t))); d.show(); p.setFocus(); app.d = d
    e.textChanged.connect(lambda t: (len(t) == 40 and not seen) and (seen.append(1), after(0, pop)))
elif CASE == "swap":  # the same page again, its buttons in other places
    def page(n):
        clear(); label("Remove the account?"); label("") if n else None
        for name in (("Cancel", "Delete"), ("Delete", "Cancel"), ("Delete", "Keep"))[min(n, 2)]: button(name, lambda: after(150, lambda: page(n + 1)))
    page(0)
elif CASE == "shop": label("Shop"); [(label("Product %s" % n), button("Add to cart", lambda n=n: log("added " + n))) for n in "ABC"]
elif CASE == "twice": label("Files"); [(label("report-%d" % i), button("Delete", lambda i=i: log("deleted %d" % i))) for i in (1, 2, 3)]
elif CASE == "moving":
    label("List"); top = W.QWidget(); top.setFixedHeight(10); v.addWidget(top); button("Archive"); button("Delete all"); n = [0]
    t = C.QTimer(win); t.timeout.connect(lambda: (n.__setitem__(0, n[0] + 1), top.setFixedHeight(min(400, 10 + 12 * n[0])))); t.start(60)
v.addStretch(); win.show(); app.exec()
