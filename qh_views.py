"""Views: is this a screen that we know?

Two screens are the same view when every difference between them has a known
explanation, not when they are alike: a likeness score takes a page with an
error message on it for the page without. A Reading lists what is on the
screen; a View knows what was there on earlier visits, and so what changes.

Nothing here looks at the screen or acts.
"""

from collections import Counter, namedtuple

Reading = namedtuple("Reading", "controls lists texts unread")
# controls: Counter of (role, words, box); box: the names of what it stands in
# lists:    set of (box, the roles in one of its rows)
# texts:    Counter of box, one for each plain text in it (not its words:
#           they change, and may be private)
# unread:   set of boxes that were cut off; None in it = the whole window


def plain(words):
    """One label however it is written: "Save As...", "save as"."""
    words = " ".join(str(words or "").replace("...", "…").split()).casefold()
    return words.rstrip("… ") or words


def reading(controls=(), lists=(), texts=(), unread=()):
    return Reading(Counter((r, plain(w), tuple(b)) for r, w, b in controls),
                   {(tuple(b), tuple(row)) for b, row in lists},
                   Counter(tuple(b) for b in texts),
                   {b if b is None else tuple(b) for b in unread})


class View:
    def __init__(self, first, name=""):
        self.name, self.visits = name, 1
        self.fixed = Counter(first.controls)  # there on every visit
        self.changing = set()                 # (role, box) whose words vary
        self.lists, self.always = set(first.lists), set(first.lists)
        self.texts = {b: {n} for b, n in first.texts.items()}

    def learn(self, now):
        """Another visit, of which it is certain that it is this view."""
        if now.unread:
            return  # what is missing there may only not have been read
        both = self.fixed & now.controls
        for role, _, box in (self.fixed - both) + (now.controls - both):
            self.changing.add((role, box))
        self.fixed = both
        self.lists |= now.lists
        self.always &= now.lists
        for box in set(self.texts) | set(now.texts):
            self.texts.setdefault(box, {0}).add(now.texts.get(box, 0))
        self.visits += 1

    def compare(self, now):
        """(unexplained differences, what could not be told). Both empty: it
        is this view."""
        out, unknown = [], []

        def missing(what, box):
            # not read is not the same as not there
            cut = any(b is None or box[:len(b)] == b for b in now.unread)
            (unknown if cut else out).append(what)
        for role, words, box in self.fixed - now.controls:
            missing("gone: %s %r" % (role, words), box)
        for role, words, box in now.controls - self.fixed:
            if (role, box) not in self.changing:
                out.append("new: %s %r" % (role, words))
        for box, row in now.lists - self.lists:
            out.append("new kind of row in %s" % where(box))
        for box, row in self.always - now.lists:
            missing("list gone from %s" % where(box), box)
        for box in set(self.texts) | set(now.texts):
            seen, count = self.texts.get(box, {0}), now.texts.get(box, 0)
            if count in seen or \
                    len(seen) > 1 and min(seen) <= count <= max(seen):
                continue
            what = "%d texts in %s, not %s" % (
                count, where(box), " or ".join(map(str, sorted(seen))))
            if count < min(seen):
                missing(what, box)
            else:
                out.append(what)
        return out, unknown

    def saved(self):
        return {"name": self.name, "visits": self.visits,
                "fixed": [[r, w, list(b), n]
                          for (r, w, b), n in self.fixed.items()],
                "changing": [[r, list(b)] for r, b in self.changing],
                "lists": [[list(b), list(r), (b, r) in self.always]
                          for b, r in self.lists],
                "texts": [[list(b), sorted(n)]
                          for b, n in self.texts.items()]}

    @classmethod
    def load(cls, saved):
        view = cls(reading(), saved["name"])
        view.visits = saved["visits"]
        view.fixed = Counter({(r, w, tuple(b)): n
                              for r, w, b, n in saved["fixed"]})
        view.changing = {(r, tuple(b)) for r, b in saved["changing"]}
        view.lists = {(tuple(b), tuple(r)) for b, r, _ in saved["lists"]}
        view.always = {(tuple(b), tuple(r)) for b, r, a in saved["lists"] if a}
        view.texts = {tuple(b): set(n) for b, n in saved["texts"]}
        return view


def where(box):
    return repr(box[-1]) if box else "the window"


def where_am_i(views, now):
    """(View, "yes", []) for the one view that fits; else (None or the nearest
    view, "unsure", why). All views are compared: when two fit, taking the
    first one would hide it."""
    fits, near = [], []
    for view in views:
        out, unknown = view.compare(now)
        if not out and not unknown:
            fits.append(view)
        else:
            near.append((len(out) + len(unknown), len(near), view,
                         out + unknown))
    if len(fits) == 1:
        return fits[0], "yes", []
    if fits:
        return None, "unsure", ["%d known screens fit" % len(fits)]
    if not near:
        return None, "unsure", ["no screen of this program is known"]
    _, _, view, why = min(near)[:4]
    return view, "unsure", why
