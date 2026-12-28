"""The pages of a program as it tells them itself, through its accessibility
tree (qh_tree), with those that are not in view yet: many toolkits keep the
hidden tabs and the next steps of a form in there. So the map (qh_pages) of a
program that nobody has used before is known at once, and nothing is pressed
for it. Only labels are taken, never what a field holds.
"""

import qh_page
import qh_text

KINDS = {"entry": "text", "password text": "text", "editbar": "text",
         "date editor": "text", "spin button": "number", "combo box": "list",
         "check box": "tick", "switch": "switch", "radio button": "choice",
         "button": "button"}
GROUPS = {"panel", "grouping", "filler", "form", "section"}
STACKS = {"layered pane", "page tab list"}  # one child of them is in view
ITEMS = {"page tab", "list item", "tree item", "table cell"}
MOST_OPTIONS = 40


class Part:
    """One page: title, controls (qh_page.Control without places), name: the
    tab or the entry of a side list that opens it, or None; stack: which
    pages lie on top of one another; shown: is it in view?"""

    def __init__(self, stack=None, shown=True):
        self.title, self.controls, self.name = "", [], None
        self.stack, self.shown = stack, shown


def parts(tree, top):
    """[Part] in the program's own order."""
    out, lists = [Part()], []

    def filled(n):
        """Is anything in there that can be set or pressed?"""
        return n.role in KINDS or is_field(n) or any(
            filled(c) for c in n.inner)

    def is_stack(n):
        """Do its children lie on top of one another?"""
        if n.role == "layered pane":
            return True
        some = [c for c in n.inner if c.role not in KINDS and
                not is_field(c) and filled(c)]
        return len(some) > 1 and sum(
            "showing" in c.states for c in some) == 1 and (
                n.role in STACKS or len({c.role for c in some}) == 1)

    def visit(n, part, around):
        if n.role in ("menu bar", "menu", "popup menu", "tool bar",
                      "scroll bar", "table", "tree", "tree table"):
            return
        if is_field(n) or n.role in KINDS:
            part.controls.append((n, around))
            return
        if n.role in ("label", "static", "heading", "caption") and \
                n.name.strip():
            part.controls.append((n, around))
            return
        if n.role in GROUPS and n.name.strip():
            around = n.name
        names = [c for c in n.inner if c.role in ITEMS]
        if len(names) > 1 and all(not c.inner or not filled(c)
                                  for c in names):
            lists.append((n, [c.name for c in names]))
            return
        if is_stack(n):
            stack = [c for c in n.inner if c.role not in KINDS]
            for c in stack:
                mine = Part(n, "showing" in c.states)
                mine.name = c.name if c.role == "page tab" else None
                out.append(mine)
                visit(c, mine, "")
            return
        for c in n.inner:
            visit(c, part, around)
    visit(top, out[0], "")

    # the names of the pages: as many tabs, or entries of a list beside them
    for stack in {id(p.stack): p.stack for p in out if p.stack}.values():
        mine = [p for p in out if p.stack is stack]
        fit = [names for _, names in lists if len(names) == len(mine)]
        if len(fit) == 1:
            for p, name in zip(mine, fit[0]):
                p.name = p.name or name
    # what lies around them is seen together with the one in front
    front = [p for p in out[1:] if p.shown]
    if len(out) > 1:
        around = [c for c in out[0].controls if "showing" in c[0].states]
        for p in front[:1]:
            p.controls += around
        del out[0]
    closed = [n for p in out for n, _ in p.controls if n.role == "combo box"
              and not n.inner]
    if closed:
        tree.unfold(closed, MOST_OPTIONS)
    by = tree.labelled([n for p in out for n, _ in p.controls
                        if n.role not in ("label", "button")])
    return [_named(p, by) for p in out if p.controls]


def is_field(n):
    return n.role == "text" and "editable" in n.states


def _named(part, by):
    """Find the label and the group of each control: what the program tells,
    else the text that comes before it."""
    out, before, group, last = [], None, "", None
    texts = [n.name.strip() for n, _ in part.controls if n.role in (
        "label", "static", "heading", "caption")]
    for n, around in part.controls:
        if n.role in ("label", "static", "heading", "caption"):
            before, last = n.name.strip(), None
            continue
        kind = KINDS.get(n.role, "text")
        own = "" if kind == "list" else _clean(n.name)
        label = _clean(by.get((n.bus, n.path)) or "")
        if own and (not label or kind in ("choice", "tick", "switch",
                                          "button")):
            label = own
        elif not label and before:
            label, before = _clean(before), None
        if kind in ("choice", "tick"):
            if last != kind:  # the first one: what is said just before it
                group = around or (before if before and (
                    kind == "choice" or before.rstrip()[-1:] in ":?") else "")
                before = None
        else:
            group = ""
        last = kind
        if kind in ("text", "number", "list"):
            before = None
        if not qh_text.plain(label):
            continue
        offers = [i.name for c in n.inner for i in ([c] + c.inner)
                  if i.role in ("list item", "menu item") and i.name] \
            if kind == "list" else []
        out.append((qh_page.Control(kind, label, (0, 0, 1, 1), None,
                                    _clean(group)), offers))
    part.title = texts[0] if texts else ""
    part.controls = out
    return part


def _clean(text):
    """A label without the mark of its key, as in "&Name"."""
    text = " ".join(str(text).split())
    if text.count("&") == 1 and " & " not in text:
        text = text.replace("&", "")
    return text.strip()


def learn(book, tree, top):
    """Put the pages into the map (qh_pages.Pages); how many of them have
    something to fill in."""
    some, numbers = parts(tree, top), {}
    for p in some:
        page = qh_page.Page([c for c, _ in p.controls])
        at = book.saw(page)
        if at is None:
            continue
        numbers[id(p)] = at
        for c, offers in p.controls:
            if offers:
                book.offers(at, c, offers)
    mine = [p for p in some if id(p) in numbers]
    for a in mine:
        for b in mine:
            if a.stack is not None and a.stack is b.stack and b.name and \
                    a is not b:
                book.led(numbers[id(a)], b.name, numbers[id(b)], True)
    book.together([numbers[id(p)] for p in mine])
    return sum(any(c.kind != "button" for c, _ in p.controls) for p in mine)
