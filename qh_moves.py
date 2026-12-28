"""Where each button leads: a book of the views of one program and the moves
between them, and a walk along known moves that stops at the first surprise.

The hands are given: `read()` -> qh_views.Reading of the window now, and
`press(control)` -> True, or False when that control is not there exactly once.
A control is (role, words, box) as in a Reading. Nothing about any program is
in here.
"""

import json
import os
import re
import time
from collections import Counter, deque

import qh_views

SEEN = 2          # a move is used on a walk after it led there so often
ARRIVE_S = 4.0    # so long a known view may take to come up
STILL_S = 0.25    # an unknown one counts when it stood still for so long
NEWEST = 30       # so many views are kept that no known way needs
# these change something outside the window or for good: a walk never presses
# them by itself, the AI does. Whole words, in the user's likely languages.
CAREFUL = re.compile(
    r"\b(delete|remove|erase|discard|send|submit|publish|post|share|pay|buy|"
    r"order|book it|purchase|confirm|uninstall|format|reset|overwrite|"
    r"empty|quit|sign out|log out|shut down|restart|"
    r"eliminar|borrar|quitar|descartar|enviar|publicar|compartir|pagar|"
    r"comprar|pedir|confirmar|desinstalar|formatear|restablecer|vaciar|salir|"
    r"cerrar sesión|apagar|reiniciar|"
    r"apagar|excluir|remover|descartar|partilhar|encomendar|repor|"
    r"esvaziar|sair|terminar sessão|desligar)\b", re.I)


class Book:
    def __init__(self, path=None):
        self.path, self.views, self.moves = path, [], {}
        # moves: {(from, control): Counter of the views it led to}
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    saved = json.load(f)
                self.views = [qh_views.View.load(v) for v in saved["views"]]
                for a, (role, words, box), to in saved["moves"]:
                    self.moves[a, (role, words, tuple(box))] = Counter(
                        {int(b): n for b, n in to.items()})
            except (OSError, ValueError, KeyError, TypeError):
                self.views, self.moves = [], {}

    def save(self):
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        new = "%s.%d" % (self.path, os.getpid())
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                               0o600), "w", encoding="utf-8") as f:
            json.dump({"views": [v.saved() for v in self.views],
                       "moves": [[a, c, to] for (a, c), to
                                 in self.moves.items()]}, f)
        os.replace(new, self.path)

    def where(self, now):
        """(number of the view or None, why not)."""
        view, answer, why = qh_views.where_am_i(self.views, now)
        if answer == "yes":
            return self.views.index(view), []
        return None, why

    def add(self, now, name=""):
        """The number of this view; a new one when it is not known."""
        at, _ = self.where(now)
        if at is None:
            self.views.append(qh_views.View(now, name))
            at = len(self.views) - 1
        return at

    def learn(self, before, control, after):
        self.moves.setdefault((before, control), Counter())[after] += 1

    def leads_to(self, at, control):
        """The one view that this control always led to, or None."""
        to = self.moves.get((at, control))
        if to and len(to) == 1:
            (view, times), = to.items()
            if times >= SEEN and not CAREFUL.search(control[1]):
                return view
        return None

    def forget(self):
        """Keep the views on known ways, and the newest of the others. A web
        page is another view each time it changes: there would be no end of
        them, each click would take longer than the one before, and what stands
        in them (names of tabs, links) may be private."""
        ways = set()
        for a, control in self.moves:
            to = self.leads_to(a, control)
            if to is not None:
                ways |= {a, to}
        gone = set([v for v in range(len(self.views))
                    if v not in ways][:-NEWEST])
        if not gone:
            return
        kept = [v for v in range(len(self.views)) if v not in gone]
        number = {v: i for i, v in enumerate(kept)}
        self.views = [self.views[v] for v in kept]
        self.moves = {
            (number[a], control): Counter({number[b]: n for b, n in to.items()})
            for (a, control), to in self.moves.items()
            if a not in gone and not gone & to.keys()}

    def has(self, view, words):
        """The controls of a view with just these words."""
        words = qh_views.plain(words)
        return [c for c in self.views[view].fixed if c[1] == words]

    def route(self, at, words):
        """[(control, view it leads to)] to the nearest view that has a
        control with these words, and that control; None: no way is known."""
        came, todo = {at: None}, deque([at])
        while todo:
            v = todo.popleft()
            goal = self.has(v, words)
            if len(goal) == 1 and self.views[v].fixed[goal[0]] == 1:
                way = []
                while came[v]:
                    before, control = came[v]
                    way.append((control, v))
                    v = before
                return way[::-1], goal[0]
            for (a, control) in self.moves:
                to = self.leads_to(a, control) if a == v else None
                if to is not None and to not in came:
                    came[to] = v, control
                    todo.append(to)
        return None


def arrive(book, read, expected=None, leaving=None, clock=time.monotonic, nap=time.sleep):
    """Wait until the window shows a view: (number or None, Reading). With an
    expected one it returns the moment that is there. The one it is `leaving`
    does not count as another one: the program may only be slow."""
    start = still = clock()
    last = None
    while True:
        now = read()
        if expected is not None and \
                book.views[expected].compare(now) == ([], []):
            return expected, now
        t = clock()
        if now != last:
            last, still = now, t
        at = None
        if t - still >= STILL_S:
            at = book.where(now)[0]
            if expected is None or at is not None and \
                    at not in (expected, leaving):
                return at, now
        if t - start > ARRIVE_S:
            return at, now
        nap(0.02)


def walk(book, read, press, words, **timing):
    """Go to the control with these words along known moves, and stop in front
    of it. (control, view, []) or (None, view or None, why): then the AI has
    to look, with what is different as its hint."""
    at, now = arrive(book, read, **timing)
    if at is None:
        return None, None, ["unknown screen: " + "; ".join(
            book.where(now)[1][:3])]
    found = book.route(at, words)
    if found is None:
        return None, at, ["no known way to %r from here" % words]
    way, goal = found
    for control, expected in way:
        if not press(control):
            return None, at, ["%r is not there just once" % control[1]]
        got, now = arrive(book, read, expected, at, **timing)
        if got != expected:
            out, unknown = book.views[expected].compare(now)
            return None, got, ["after %r: %s" % (control[1], "; ".join(
                (out + unknown)[:3]))]
        at = got
    return goal, at, []
