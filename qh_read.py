"""Read a window's accessibility tree into a qh_views.Reading.

`read(window)` wants a node with role, name, states (a set of words) and
children (a function); Node makes one of an AT-SPI accessible. Nothing about
any program is in here.
"""

import time

import qh_views

NAMES = {"push button": "button", "tab": "page tab"}  # older AT-SPI libraries
CONTROLS = {
    "button", "check box", "radio button", "toggle button", "menu item",
    "check menu item", "radio menu item", "tearoff menu item", "entry",
    "password text", "combo box", "menu", "page tab", "slider", "spin button",
    "link", "switch", "push button menu", "editbar", "date editor", "dial"}
TYPED = {"entry", "password text", "spin button", "editbar", "date editor"}
TEXTS = {"label", "static", "paragraph", "heading", "caption", "info bar",
         "notification", "alert", "text", "status bar", "block quote"}
LISTS = {"list", "list box", "table", "tree", "tree table", "layered pane",
         "icon view"}
ROWS = {"list item", "table row", "tree item", "table cell", "icon"}
BOXES = {"dialog", "alert", "file chooser", "frame", "window", "tool bar",
         "menu bar", "menu", "popup menu", "combo box", "page tab list",
         "status bar", "form", "landmark", "grouping", "panel", "filler",
         "scroll pane", "split pane", "document web", "document frame",
         "section", "article", "option pane", "color chooser", "font chooser"}
NAMED_ONLY = {"panel", "filler", "scroll pane", "split pane", "section",
              "grouping", "article"}  # layout, unless somebody named them
NO_NAME = {"frame", "window", "document web", "document frame"}  # a title
# tells what is open in the window, not which screen it is
STATES = ("checked", "selected", "expanded", "pressed")
MOST, DEEP, SECONDS = 3000, 60, 1.5


class Node:
    """An AT-SPI accessible."""
    names = {}

    def __init__(self, it):
        self.it = it
        role = it.get_role_name() or ""
        self.role, self.name = NAMES.get(role, role), it.get_name() or ""
        have = it.get_state_set()
        if not Node.names:
            from gi.repository import Atspi
            Node.names = {w: getattr(Atspi.StateType, w.upper())
                          for w in STATES + ("showing", "sensitive", "active",
                                             "modal")}
        self.states = {w for w, s in Node.names.items() if have.contains(s)}

    def children(self, most):
        """(nodes, whether some are left out)"""
        n = self.it.get_child_count()
        return [Node(c) for c in (self.it.get_child_at_index(i)
                                  for i in range(min(n, most)))
                if c is not None], n > most


def read(window, clock=time.monotonic):
    """(Reading, state). state: {(role, words, box): set of words} of ticks,
    choices and what is greyed out: that is not what makes it this view."""
    controls, lists, texts, unread, state = [], [], [], [], {}
    left, end = [MOST], clock() + SECONDS

    def shape(node, deep=0):
        """The roles in a row, for telling kinds of rows apart."""
        left[0] -= 1
        try:
            inner = node.children(40)[0] if deep < 4 else []
        except Exception:
            inner = []
        return (node.role,) + tuple(
            r for c in inner if "showing" in c.states
            for r in shape(c, deep + 1))

    def visit(node, box, deep):
        if left[0] <= 0 or clock() > end or deep > DEEP:
            unread.append(box)
            return
        left[0] -= 1
        role, name = node.role, node.name
        shown = "showing" in node.states
        if shown and role in CONTROLS:
            words = "" if role in TYPED and not name else name
            controls.append((role, words, box))
            now = {s for s in STATES if s in node.states}
            if "sensitive" not in node.states:
                now.add("off")
            if now:
                state[(role, qh_views.plain(words), box)] = now
        elif shown and role in TEXTS and name.strip():
            texts.append(box)
        if role in BOXES and (role not in NAMED_ONLY or name) and deep:
            box += (role if role in NO_NAME or not name else
                    "%s %s" % (role, qh_views.plain(name)),)
        try:
            inner, cut = node.children(400)
        except Exception:
            unread.append(box)
            return
        if cut:
            unread.append(box)
        rows = [c for c in inner if c.role in ROWS]
        if role in LISTS and rows:
            here = box + (role,)
            for row in {shape(c) for c in rows[:30] if "showing" in c.states}:
                lists.append((here, row))
            inner = [c for c in inner if c.role not in ROWS]
        for c in inner:
            visit(c, box, deep + 1)
    visit(window, (), 0)
    return qh_views.reading(controls, lists, texts, unread), state


def window_of(app):
    """The app's window to read: a menu or dialog that is up, the active one,
    or the last one that shows."""
    wins = [w for w in app.children(50)[0] if "showing" in w.states]
    for good in (lambda w: w.role in ("popup menu", "menu"),
                 lambda w: "modal" in w.states, lambda w: "active" in w.states,
                 lambda w: True):
        fit = [w for w in wins if good(w)]
        if fit:
            return fit[-1]
    return None
