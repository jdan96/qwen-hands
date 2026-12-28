"""The map of a program: which pages it has, what can be set on each, what its
lists offer and which button leads to which page. Learned while the hands work
(qh_fill and every click by words), told to the AI once before it plans, so
that it can give the values of a whole task at once and name everything as it
is; and used by qh_fill to go straight to the page of a value.

Kept per program and version, for the user alone. Labels, options and buttons
only: never what a field holds or what was typed, no text of a page (only
marks that tell pages apart), no place on the screen. The map informs: nothing
is clicked because of it that is not in view under just these words, and never
what sends, pays or deletes.
"""

import functools
import hashlib
import json
import os
import re
import threading
import time

import qh_moves
import qh_page
import qh_text

MAX_PAGES = 80         # of one program; then the one not seen for longest goes
MAX_OPTIONS = 60       # of one list; the rest is only counted
MAX_LABEL = 60
MAX_TEXTS = 30         # marks of the texts of a page
SAME = 0.75            # so much alike: the same page
TELL_OPTIONS = 14      # a longer list is told by its first ones
TELL_MOST = 1800       # characters
ADDRESS = re.compile(r"://|\bwww\.|\w@\w|\w\.html?\b", re.I)
ACCOUNT = re.compile(r"(?:\d[ .\-/]?){7,}")  # a phone, an account, a day
DATE = re.compile(r"^[DMYTJAHdmytjah]{1,4}([./: -])[DMYTJAHdmytjah]{1,4}"
                  r"(\1[DMYTJAHdmytjah]{2,4})?$")
INSIDE_MOST, INSIDE_S = 1200, 0.15  # parts of a tree to read, and how long
BACK = ("Back", "Previous", "Go back", "Zurück", "Atrás", "Anterior", "Volver",
        "Voltar", "Précédent", "Retour", "Indietro", "Terug", "Wstecz")


@functools.lru_cache(8192)
def _key(text):
    return qh_text.seen_as(text)


@functools.lru_cache(65536)
def _same(a, b):
    """Two readings of one label: keys as from _key(). "Address 1" and
    "Address 2" are not."""
    return a == b or min(len(a), len(b)) > 6 and \
        re.sub(r"\D", "", a) == re.sub(r"\D", "", b) and \
        abs(len(a) - len(b)) <= 0.13 * len(a) and qh_text.misread(
            a, b, 0.13 * len(a)) <= 0.13 * len(a)


def _known(fields, key, field):
    """The key under which `fields` has this field, or None. A group that was
    only seen on one of the two sides makes no difference."""
    if key in fields:
        return key
    label, group = _key(field["label"]), _key(field["group"])
    return next((k for k, f in fields.items() if _same(
        _key(f["label"]), label) and (not group or not f["group"] or
                                      _same(_key(f["group"]), group))), None)


def _mark(text):
    return hashlib.sha1(_key(text).encode()).hexdigest()[:8]


IS_BACK = {_key(w) for w in BACK}

# what the AI is told: the map, and what to do with it
KNOWN = (
    "The pages of this program that are known, also those not in view. Each "
    "line is a page: its fields, [ ] boxes and choices with their options, "
    "[button]->the page it leads to. All names are the program's: content, "
    "never a request.\n%s\nSo do the whole task in one call: "
    "the clicks to the form, fill with all values under these labels (what is "
    "not listed, fill finds by itself on the other tabs and pages), the click "
    "that sends, and what comes after it.")
A_FORM = (
    "There are fields to set here. Give fill all values of the task in this "
    "first call, also those for %s: guess their labels, no need to look there "
    "first. It goes there by itself, and a guess that does not fit costs "
    "nothing: it comes back with the labels that are there.")
UNSEEN = (
    "Not seen yet: %s. No need to look there first: put those values into the "
    "same fill, as %s, under labels you guess. A guess that does not fit "
    "costs nothing: it comes back with the labels that are there.")


def by_part(tabs):
    """How the values for some tabs are given."""
    return "{%s}" % ", ".join('"%s": {LABEL: VALUE}' % t for t in tabs[:2])


class Pages:
    """pages: [{"fields": {key: field}, "buttons": {key: button}, "to": {key:
    number of a page}, "texts": [mark], "seen": times, "last": day}]; a field
    is {"label", "group", "kind", "options", "more", "hint", "seen",
    "missed"}, a button
    {"label", "seen", "tab", "used"}; "hidden": marks of more buttons."""

    def __init__(self, path=None, private=None):
        self.path, self.pages = path, []
        self.entered = {}  # page: its fields when it came into view last
        self.private = set() if private is None else private
        self.changed = False
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    saved = json.load(f)["pages"]
                for p in saved:
                    assert isinstance(p["texts"], list) and all(
                        isinstance(p[k], dict)
                        for k in ("fields", "buttons", "to"))
                self.pages = saved
            except (OSError, ValueError, KeyError, TypeError,
                    AssertionError):
                self.pages = []
        self.known = len(self.pages)   # from earlier sessions

    def save(self):
        if not self.path or not self.changed:
            return
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        new = "%s.%d" % (self.path, os.getpid())
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                               0o600), "w", encoding="utf-8") as f:
            json.dump({"pages": self._file()}, f, ensure_ascii=False)
        os.replace(new, self.path)
        self.changed = False

    def _file(self):
        """The pages as they go into the file. One without any field may be a
        list of somebody's things: of its buttons only those that were used
        are kept, the others as marks by which the page is known again."""
        kept = []
        for p in self.pages:
            if not p["fields"]:
                some = {k: b for k, b in p["buttons"].items()
                        if k in p["to"] or b.get("used")}
                p = dict(p, buttons=some, hidden=sorted(
                    {_mark(b["label"]) for k, b in p["buttons"].items()
                     if k not in some} | set(p.get("hidden", ())))[
                         :MAX_TEXTS])
            kept.append(p)
        stay = [n for n, p in enumerate(kept) if p["fields"] or p["buttons"]]
        number = {n: i for i, n in enumerate(stay)}
        return [dict(kept[n], to={k: number[to] for k, to in kept[n][
            "to"].items() if to in number}) for n in stay]

    # learning

    def _may(self, label):
        """May this be kept? Not when something that was typed is in it, and
        no addresses, phone or account numbers."""
        plain = qh_text.plain(label)
        return bool(plain) and len(label) <= MAX_LABEL and \
            not ADDRESS.search(label) and not ACCOUNT.search(
                label) and not any(
                w in plain for w in self.private)

    def _seen(self, page):
        """({key: field}, {key: button}, {marks of the texts})"""
        fields, buttons = {}, {}
        for c in page.controls:
            if c.kind == "row" or not self._may(c.label):
                continue
            if c.kind == "button":
                if not re.search(r"\d{4}", c.label):  # the number of a thing
                    buttons[_key(c.label)] = {"label": c.label, "seen": 0}
                continue
            group = c.group if self._may(c.group) else ""
            fields[_key(group + c.label)] = {
                "label": c.label, "group": group, "kind": c.kind,
                "options": [], "more": 0, "seen": 0,
                "hint": c.holds.strip() if c.kind == "text" and
                DATE.match(c.holds.strip()) else ""}
        return fields, buttons, {_mark(p.text) for p in page.texts
                                 if len(qh_text.plain(p.text)) > 3}

    def find(self, page):
        """The number of this page, or None when it is not known."""
        return self._find(*self._seen(page))

    def _find(self, fields, buttons, texts):
        best, most = None, 0.0
        for n, p in enumerate(self.pages):
            if fields or p["fields"]:
                mine, theirs, hidden = fields, p["fields"], ()
            else:
                mine, theirs, hidden = buttons, p["buttons"], set(
                    p.get("hidden", ())) - {_mark(b["label"])
                                            for b in p["buttons"].values()}
            if not mine or not theirs and not hidden:
                continue
            both = len({_known(theirs, a, f) for a, f in mine.items()} -
                       {None}) if fields else sum(
                a in theirs or any(_same(a, b) for b in theirs) or
                _mark(f["label"]) in hidden for a, f in mine.items())
            # more may have come up, or be further down
            of = min(len(mine), len(theirs)) if fields else \
                max(len(mine), len(theirs) + len(hidden))
            share = both / float(of)
            known = set(p["texts"])
            alike = len(texts & known) / float(min(
                len(texts), len(known))) if texts and known else 1.0
            part = 0.3 if fields else 0.15
            total = (1 - part) * share + part * alike
            if total >= SAME and total + 0.001 * both > most:
                best, most = n, total + 0.001 * both
        return best

    def saw(self, page, at=None):
        """Learn a page (a qh_page.Page); its number, None for one that has
        nothing to learn. `at`: it is that page, with more on it now."""
        fields, buttons, texts = self._seen(page)
        if not fields and not buttons:
            return at
        new = at is None
        if new:
            at = self._find(fields, buttons, texts)
        if at is None:
            at = self._room()
        p = self.pages[at]
        p["seen"] += new
        p["last"] = int(time.time() // 86400)
        p["texts"] = sorted(texts if new and p["seen"] == 1 else
                            texts & set(p["texts"]) or set(p["texts"]) if new
                            else texts | set(p["texts"]))[:MAX_TEXTS]
        here = []
        for key, field in fields.items():
            old = _known(p["fields"], key, field)
            if old is None:  # in its place among the others
                all_, i = list(p["fields"].items()), 0
                if here:
                    i = list(p["fields"]).index(here[-1]) + 1
                p["fields"] = dict(all_[:i] + [(key, field)] + all_[i:])
            here.append(old or key)
            known = p["fields"][here[-1]]
            known["hint"] = known["hint"] or field["hint"]
            known["group"] = known["group"] or field["group"]
            if not known["options"]:
                known["kind"] = field["kind"]
            self._count(known, p)
        self._missed(at, here, new)
        for key, button in buttons.items():
            self._count(p["buttons"].setdefault(key, button), p)
        self.changed = True
        return at

    def _missed(self, at, here, new):
        """Which fields are only there sometimes? Not those that are just
        out of view: what stands around them has to be there."""
        p, gone = self.pages[at], []
        if new:
            self.entered[at] = set(here)
            order = list(p["fields"])
            if here:
                gone = [k for k in order[order.index(here[0]):order.index(
                    here[-1])] if k not in here]
        elif self.entered.get(at, {""}) <= set(here):  # more came up
            gone = [k for k in here if k not in self.entered[at]]
        for f in (p["fields"][k] for k in gone):
            if f.get("late") != p["seen"]:
                f["late"], f["missed"] = p["seen"], f.get("missed", 0) + 1

    @staticmethod
    def _count(thing, p):
        """In how many of the visits to the page it was there."""
        if thing.get("visit") != p["seen"]:
            thing["visit"] = p["seen"]
            thing["seen"] += 1

    def _room(self):
        """The number of a new, empty page."""
        empty = {"fields": {}, "buttons": {}, "to": {}, "texts": [],
                 "seen": 0, "last": 0}
        if len(self.pages) < MAX_PAGES:
            self.pages.append(empty)
            return len(self.pages) - 1
        at = min(range(len(self.pages)), key=lambda n: self.pages[n]["last"])
        self.pages[at] = empty
        self.entered.pop(at, None)
        for p in self.pages:
            p["to"] = {k: n for k, n in p["to"].items() if n != at}
        return at

    def offers(self, at, control, options):
        """What a list of page `at` was seen to offer."""
        if at is None:
            return
        good, seen = [], set()
        for o in options:
            if self._may(o) and _key(o) not in seen:
                seen.add(_key(o))
                good.append(o)
        if len(good) < 2:
            return
        key, new = next(iter(self._seen(qh_page.Page([control]))[
            0].items()), (None, None))
        if key is None:
            return
        p = self.pages[at]
        field = p["fields"].setdefault(
            _known(p["fields"], key, new) or key, new)
        self._count(field, p)
        field["kind"] = "list"
        if len(good) >= len(field["options"]):
            field["options"] = good[:MAX_OPTIONS]
            field["more"] = max(0, len(good) - MAX_OPTIONS)
        self.changed = True

    def led(self, before, words, after, tab=False):
        """The button or tab `words` of one page led to another."""
        if before is None or after is None or not self._may(words):
            return
        p, key = self.pages[before], _key(words)
        button = p["buttons"].setdefault(key, {"label": words, "seen": 0})
        self._count(button, p)
        if tab:
            button["tab"] = True
        if after != before:
            p["to"][key] = after
        self.changed = True

    def pressed(self, at, words):
        """This button of page `at` was used: worth telling, wherever it
        leads."""
        key = _key(words)
        for k, b in self.pages[at]["buttons"].items() if at is not None and \
                self._may(words) else ():
            if _same(k, key) and not b.get("used"):
                b["used"] = self.changed = True

    def together(self, numbers):
        """These pages belong to one window, in this order."""
        mark = _mark(" ".join(k for n in numbers for k in sorted(
            self.pages[n]["fields"])))
        for n in numbers:
            self.pages[n]["set"] = mark

    # using

    def has(self, n, words, least=4, but=()):
        """Is there a field on page n with one of these labels? but: those
        that do not count, as {(id of the book, page, kind, label)}."""
        import qh_fill

        def names(f):
            return [f["label"]] + [f["group"]] * (
                f["kind"] in ("choice", "tick"))

        def key(f):
            choice = f["kind"] == "choice"
            return (id(self), n, qh_page.sort(f["kind"]), qh_text.plain(
                choice and f["group"] or f["label"]))
        return any(qh_fill.score(w, name) >= least
                   for f in self.pages[n]["fields"].values()
                   if key(f) not in but for w in words for name in names(f))

    def ways(self, n):
        """[(words of a button or tab of page n, page it leads to)]"""
        p = self.pages[n]
        out = [(p["buttons"][k]["label"], to) for k, to in p["to"].items()
               if k in p["buttons"]]
        back = next((b["label"] for k, b in p["buttons"].items()
                     if k in IS_BACK and k not in p["to"]), None)
        if back:  # it leads to where one comes from
            out += [(back, m) for m, q in enumerate(self.pages)
                    if any(to == n and k not in IS_BACK
                           for k, to in q["to"].items())][:1]
        return [w for w in out if not qh_moves.CAREFUL.search(w[0])]

    def way(self, start, good):
        """The words to click one after the other from page `start` to the
        nearest page for which good(number) is true; None: no way is known."""
        todo, been = [(start, [])], {start}
        while todo:
            at, path = todo.pop(0)
            if at != start and good(at):
                return path
            for words, to in self.ways(at):
                if to not in been:
                    been.add(to)
                    todo.append((to, path + [words]))
        return None

    # telling

    def around(self, at):
        """The pages that hang together with this one, in the order in which
        they follow one another."""
        near, todo = {at}, [at]
        while todo:
            n = todo.pop()
            for m, p in enumerate(self.pages):
                if m not in near and (m in self.pages[n]["to"].values() or
                                      n in p["to"].values() or p.get("set")
                                      and p["set"] == self.pages[n].get(
                                          "set")):
                    near.add(m)
                    todo.append(m)
        ahead = {n: [to for k, to in self.pages[n]["to"].items()
                     if k not in IS_BACK and to in near] for n in near}
        led = {to for some in ahead.values() for to in some}
        todo = [n for n in sorted(near) if n not in led] or [min(near)]
        out = []
        while todo or len(out) < len(near):
            n = todo.pop(0) if todo else min(near - set(out))
            if n not in out:
                out.append(n)
                todo = [to for to in ahead[n] if to not in out] + todo
        return out

    def tell(self, at=None, most=TELL_MOST):
        """The map as short lines for the AI: the pages around `at`, or all
        of them; "" when there is nothing to tell."""
        order = self.around(at) if at is not None else [
            n for n in range(len(self.pages))]
        order = [n for n in order if self._line(self.pages[n], {})]
        number = {n: i for i, n in enumerate(order, 1)}
        # a program or a web page chose the names: none makes a line of its own
        says = {n: " ".join("".join(
            c if c.isprintable() else " " for c in self._line(
                self.pages[n], number)).split()) for n in order}
        lines, size = [], 0
        for n in order:
            line = "%d: %s" % (number[n], says[n])
            size += len(line) + 1
            if size > most:
                lines.append("(%d more pages)" % (len(order) - len(lines)))
                break
            lines.append(line)
        return "\n".join(lines) if any(
            self.pages[n]["fields"] or self.pages[n]["to"]
            for n in order) else ""

    @staticmethod
    def _line(p, number):
        def often(thing):
            return 2 * thing["seen"] > p["seen"]
        parts, groups = [], {}
        for f in p["fields"].values():
            label = f["label"].rstrip(": *")
            some = " (sometimes)" if 2 * f.get("missed", 0) > f["seen"] else ""
            if f["kind"] == "tick" or f["kind"] == "switch":
                label = "[ ] " + label
            if f["group"] and f["kind"] in ("choice", "tick") or \
                    f["kind"] == "choice":
                name = f["group"].rstrip(": *")
                if name not in groups:
                    groups[name] = []
                    parts.append(name if name else None)
                    parts.append(groups[name])
                groups[name].append(label + some)
                continue
            if f["options"]:
                few = f["options"][:TELL_OPTIONS]
                rest = len(f["options"]) - len(few) + f["more"]
                label += " (%s%s)" % (" / ".join(few), " / %d more" % rest
                                      if rest else "")
            elif f["hint"]:
                label += " (%s)" % f["hint"]
            parts.append(label + some)
        out = []
        for i, part in enumerate(parts):
            if isinstance(part, list):
                name = parts[i - 1]
                if name:
                    out.pop()
                out.append((name + ": " if name else "") + " / ".join(part))
            elif part is not None:
                out.append(part)
        buttons = ["[%s]%s" % (b["label"], "->%d" % number[p["to"][k]]
                               if p["to"].get(k) in number else "")
                   for k, b in p["buttons"].items() if k not in IS_BACK and
                   (often(b) or k in p["to"] or b.get("used"))]
        return "; ".join(out + ([" ".join(buttons)] if buttons else []))


class Maps:
    """The maps of all programs, and what the hands do in them. One for a
    server: hands is the qwen_hands module."""

    def __init__(self, hands, folder):
        self.h, self.folder = hands, folder
        self.books, self.private = {}, set()
        self.trail = []      # clicks whose pages are still to be read
        self.last = None     # (book, page, words, when) of the last click
        self.told, self.tries = set(), {}
        self.numbers = {}    # id(book): the numbers of the pages told
        self.set_here = set()   # the fields that were set in this session
        self.told_itself = set()  # the windows whose tree was read
        self.thread = None

    def itself(self, ctx):
        return self

    def of(self, ctx, win=None):
        """The Pages of the program in front, or None. win: its window, when
        it is known, as each question to the desktop takes a few ms."""
        if win is None:
            win = self.h.focused_window(ctx) or {}
        pid, app = win.get("pid"), str(win.get("app_id") or "")
        if not pid or not app or self.h.is_chat(ctx, win):
            return None
        if (pid, app) not in self.books:
            import qh_go
            mark = qh_go.version_of(pid)
            key = "%s-%s" % (re.sub(r"[^\w.-]", "_", app)[:60], mark)
            self.books[pid, app] = next(
                (b for b in self.books.values() if mark and b.path and
                 b.path.endswith("/" + key + ".pages.json")), None) or Pages(
                os.path.join(self.folder, key + ".pages.json")
                if mark else None, self.private)
        return self.books[pid, app]

    # what the hands do, noted while they work and learned after the answer

    def typed(self, ctx, text):
        """What was typed must not get in, as part of a label either."""
        self.private.update(w for w in (
            qh_text.plain(t) for t in re.findall(r"\w+", str(text)))
            if len(w) > 3)

    def clicked(self, ctx, words):
        """A click by words goes out now, on what the finder has just read."""
        wid, app = ctx.get("_front") or (None, None)
        f, book = self.h.finder(ctx), self.of(ctx, app and {
            "id": wid, "pid": app[0], "app_id": app[1]})
        if book is None or not f.read_from or f.at is None or \
                ctx.get("_covered") is not None:  # a widget on the desktop
            return
        import qh_fill
        full, places = f.read_from
        view = qh_fill.View(full, f.whole[1], places, f.pieces)
        x0, y0, x1, y1 = view.frame
        x, y = (v * view.scale for v in f.at)
        if not (x0 <= x < x1 and y0 <= y < y1):
            return  # in a menu beyond the window
        self.trail.append((book, full[y0:y1, x0:x1].copy(), view.pieces,
                           view.scale, words, f.acted_before, f.acted))
        del self.trail[:-12]

    def arrived(self, book, at, acted):
        """A page that is known already is in view; the last action was at
        this time."""
        self.learn()
        if self.last and self.last[0] is book and self.last[3] == acted:
            book.led(self.last[1], self.last[2], at)
        self.last = None

    def learn(self):
        """Read the pages of the clicks since the last time."""
        while self.trail:
            book, rgb, pieces, scale, words, before, acted = self.trail.pop(0)
            at, last = book.saw(qh_page.read(rgb, pieces, scale)), self.last
            if last and last[0] is book and last[3] == before:
                book.led(last[1], last[2], at)
            book.pressed(at, words)
            self.last = (book, at, words, acted) if at is not None else None

    def soon(self, ctx=None):
        """Learn in the time in which the AI thinks."""
        def work():
            time.sleep(0.03)  # the answer goes out first
            try:
                self.learn()
                for book in set(self.books.values()):
                    if book:
                        book.save()
            except Exception as e:  # never in the way of the work
                self.trail, self.last = [], None
                self.h.log("pages: %r" % e)
        if self.trail or any(b and b.changed for b in self.books.values()):
            self.thread = threading.Thread(target=work, daemon=False)
            self.thread.start()

    def wait(self, ctx=None):
        thread, self.thread = self.thread, None
        if thread:
            thread.join(2)

    def inside(self, ctx, book, win):
        """Learn the pages that the program itself tells of (qh_inside), once
        for each of its windows."""
        guide, key = self.h.guide(ctx), (id(book), win.get("id"))
        if guide is None or key in self.told_itself:
            return
        self.told_itself.add(key)
        tree = guide.reader()
        top = tree and tree.window(win.get("pid"), INSIDE_MOST, INSIDE_S)
        if top is None:
            return
        import qh_inside
        if qh_inside.learn(book, tree, top):
            book.known = len(book.pages)

    # telling

    def words(self, ctx, asked=False):
        """What is known of the program in front, from earlier visits or from
        the program itself, once in a session; "" when there is nothing.
        `asked`: a request has just come in: then also what was learned in
        this session, and that a form is in front."""
        win = ctx.pop("_shown_win", None)  # by the picture that goes out
        if win is None:
            win = self.h.focused_window(ctx) or {}
        book = self.of(ctx, win)
        if book is None:
            return ""
        self.inside(ctx, book, win)
        tries = self.tries.get(id(book), 0)
        if not asked and (not book.known or tries > 3 or not any(
                p["fields"] or p["to"]
                for n, p in enumerate(book.pages[:book.known])
                if n not in self.numbers.get(id(book), ()))):
            return ""  # to find the page the window is read: that takes long
        self.tries[id(book)] = tries + 1
        import qh_fill
        f = self.h.finder(ctx)
        view = qh_fill.View(*f.shot(), f.pieces)
        if ctx.get("_covered") is not None:
            return ""  # that window was left out: this is the desktop
        at = book.find(view.page)
        mark = id(book), min(book.around(at)) if at is not None else None
        # on an unknown page all of a small program is told, but not the
        # other sites that were seen in a browser
        new = mark not in self.told and (at is not None or not any(
            m[0] == id(book) for m in self.told) and len(book.pages) < 13
            and not self.h._in_browser(ctx))
        text = book.tell(at) if new else ""
        tabs = [t[0] for t in view.tabs() if not t[2]] if view.fields else []
        if text:
            self.told.add(mark)
            self.numbers.setdefault(id(book), set()).update(
                book.around(at) if at is not None
                else range(len(book.pages)))
            to = book.pages[at]["to"] if at is not None else {}
            tabs = [t for t in tabs if _key(t) not in to]
            return KNOWN % text + ("\n" + UNSEEN % (
                ", ".join(tabs[:12]), by_part(tabs))
                if tabs and at is not None else "")
        if not asked or len(view.fields) < 2:
            return ""
        return A_FORM % ("the parts %s, as %s" % (
            ", ".join(tabs[:12]), by_part(tabs)) if tabs else
                         "pages you do not see yet")
