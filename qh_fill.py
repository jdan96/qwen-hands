"""fill: a whole form in one step. The AI gives labels and values; this finds
the field of each, sees what it is (qh_page), sets it, and goes on through the
pages, tabs and what is further down until every value has its place.

It presses only what goes on to another page of the form ("Next"), never what
sends, pays or deletes: that click is the AI's own. When something does not
fit it stops and tells what is on the page. Nothing about any program is in
here, and nothing that was typed is kept.
"""

import re

import qh_moves
import qh_page
import qh_pages
import qh_suggest
import qh_target
import qh_text

NEXT = ("Next", "Continue", "Next step", "Next page", "Weiter",
        "Nächste Seite", "Siguiente", "Continuar", "Seguinte", "Próximo",
        "Avançar", "Avanzar", "Suivant", "Continuer", "Avanti", "Continua",
        "Volgende", "Verder", "Dalej", "Nästa")
YES = ("Yes", "On", "Sí", "Sim", "Ja", "Oui", "Tak")
NO = ("No", "Off", "Não", "Nein", "Non", "Nee", "Nie")
# a page that says this is not one to go on from without being told to
BINDS = re.compile(
    r"(?i)\bby (clicking|continuing|pressing|proceeding|submitting)\b|"
    r"\bwill be (charged|sent|deleted|erased|removed|billed)\b|"
    r"\bcan ?not be undone\b|\bal (continuar|pulsar|hacer clic)\b|"
    r"\bse (cobrará|enviará|eliminará|borrará)\b|\bao (continuar|clicar)\b|"
    r"\bserá (cobrado|enviado|eliminado|apagado)\b|"
    r"\bwird (abgebucht|gesendet|gelöscht)\b|\ben continuant\b")
LOADING = re.compile(
    r"(?i)^\W*(loading|please wait|one moment|just a moment|checking|"
    r"cargando|espere|un momento|a carregar|carregando|aguarde|um momento|"
    r"wird geladen|lädt|bitte warten|einen moment|chargement|"
    r"veuillez patienter|caricamento|attendere)(\W*$|.{0,40}(…|\.\.+)\W*$)")
IS_DATE = re.compile(r"^\d{1,4}([./-])\d{1,2}\1\d{1,4}$")
MENUS = {"file", "edit", "view", "help", "tools", "archivo", "editar", "ver",
         "ayuda", "ficheiro", "ajuda", "datei", "bearbeiten", "ansicht",
         "hilfe", "fichier", "edition", "affichage", "aide"}

# what the AI reads about it, as part of run_actions
ABOUT = (
    "For a form use {\"tool\": \"fill\", \"args\": {\"values\": {LABEL: "
    "VALUE, ...}}}: one step for all values of the task that you know, also "
    "those for pages, tabs and parts further down that you have not seen. It "
    "finds each field by its label, sees by itself whether it is a text, "
    "number, list, box, switch or group of choices, sets it, and goes on with "
    "Next until every value has its place. true or false for a box or switch, "
    "for a list or a choice the words of the option: {\"From\": \"Rome\", "
    "\"Adults\": 2, \"Seat\": \"Window\", \"Newsletter\": false}. What may "
    "not be there goes into \"if_there\": {\"terms\": true}. It never presses "
    "what sends, pays or deletes: add that click after it, and fill goes on "
    "to the page with that button. When it stops, it tells what the page "
    "shows, and do(fix={\"values\": {...}}) goes on. Only for one dialog with "
    "a few text fields, as in a saved function, type_text with field is "
    "faster.")

REACT_S = 0.4      # a click on a control shows its effect within this time
NOTHING_S = 2.0    # a click on "Next" that did nothing by then does nothing
AGAIN_S = 0.8      # ...on a page that has refused to go on before
MESSAGE_S = 0.35   # a message on the same page stood there for so long
BARE_S = 1.2       # a page without any control may still be loading
POPUP_S = 0.8      # a list opens within this time
SECRET_S = 0.14    # ...one that looks like a text field within this
OFFER_S = 0.9      # the suggestions for what was typed may come this late
MAX_MOVES = 60     # pages, tabs and scrolls in one step
GUESS = 1          # the score of a place that was found by the value alone


class Stuck(Exception):
    """Why it did not go on, for the AI."""


class Gone(Stuck):
    """What was to be clicked is not on the page any more."""


class Maybe(str):
    """An option that a list may have; when not, it was not meant."""


class Entry:
    """One value to place."""

    def __init__(self, key, value, section=None, must=True):
        self.words = [w.strip() for w in str(key).split("|")
                      if qh_text.plain(w)]
        if not self.words:
            raise ValueError("%r is no label" % (key,))
        items = value if isinstance(value, list) else [value]
        if not items or not all(isinstance(v, (str, int, float))
                                for v in items):
            raise ValueError("the value of %r must be a text, a number, true "
                             "or false, or a list of choices" % self.words[0])
        self.key, self.value = key, value
        self.section, self.must = section, must
        self.done, self.why, self.tries = False, None, 0

    @property
    def name(self):
        return "%r" % self.words[0]


def entries_of(values, must=True, section=None):
    """[Entry] of {label: value}; an object as a value is a section, tab or
    page with its own labels. ValueError says what is wrong."""
    if isinstance(values, list) and all(
            isinstance(p, (list, tuple)) and len(p) == 2 for p in values):
        pairs = values
    elif isinstance(values, dict):
        pairs = values.items()
    else:
        raise ValueError("values must be an object: {label: value}")
    out = []
    for key, value in pairs:
        if isinstance(value, dict):
            out += entries_of(value, must, str(key))
        elif value is not None:
            out.append(Entry(key, value, section, must))
    return out


# -- which label is meant ---------------------------------------------------

def _piece(text):
    words = str(text).split()
    return qh_text.Piece(str(text), 0, 0, 10 * len(words), 9, 80, tuple(
        (w, 10 * i, 9) for i, w in enumerate(words)), (80,) * len(words))


def _stems(text):
    out = set()
    for word in re.findall(r"\w+", str(text)):
        word = qh_text.plain(word)
        out.add(word[:-1] if len(word) > 3 and word[-1] == "s" else word)
    return out - {""}


SMALL_WORDS = {"the", "a", "an", "of", "your", "my", "for", "to", "in", "is",
               "el", "la", "los", "las", "de", "del", "su", "tu", "o", "do",
               "da", "der", "die", "das", "le", "les", "du", "i", "you"}


def score(wanted, label):
    """5: this is the label; 4: with details beside it, or misread; 3: its
    beginning; 2: some of its words, or it is a part of what is wanted;
    0: something else."""
    if not qh_text.plain(wanted) or not qh_text.plain(label):
        return 0
    if qh_text.seen_as(wanted) == qh_text.seen_as(label):
        return 5
    ranks = [m.rank for m in qh_text.find_words([_piece(label)], wanted)]
    best = {3: 5, 2: 4, 1: 3, 0: 2}[max(ranks)] if ranks else 0
    if best >= 3:
        return best
    a, b = _stems(wanted), _stems(label)
    if a == b:
        return 4
    x, y = qh_text.seen_as(wanted), qh_text.seen_as(label)
    if min(len(x), len(y)) > 7 and qh_text.misread(
            x, y, 0.08 * len(x)) <= 0.08 * len(x):
        return 4  # "1agree to the terms"
    small = a - SMALL_WORDS
    if len(qh_text.plain(wanted)) < 4 or not small:
        return 0  # "To" is not "Go to page"
    if small == b - SMALL_WORDS:
        return 4  # "Password of the guests", "Password for guests"
    if best or small <= b:
        return 2
    other = b - SMALL_WORDS
    if other and other <= a and max(map(len, other)) >= 3:
        return 2  # "Name" for "Passenger name"
    return 0


def overlap(words, label):
    """How much of the words of one of these and of a label is the same."""
    b = _stems(label) - SMALL_WORDS
    return max(len(a & b) / float(len(a | b) or 1) for a in (
        _stems(w) - SMALL_WORDS for w in words))


def says_all(words, value, label):
    """Is this label the name of the value and the value together, "Fixed
    address" for {"Address": "Fixed"}?"""
    value = _stems(str(value)) - SMALL_WORDS
    return bool(value) and any(
        name and not name & value and name | value == _stems(
            label) - SMALL_WORDS
        for name in (_stems(w) - SMALL_WORDS for w in words))


def _one(scored, least):
    """The only best of [(score, thing)] with at least that score, or None."""
    good = sorted((s for s in scored if s[0] >= least),
                  key=lambda s: -s[0])
    if not good or len(good) > 1 and good[1][0] == good[0][0]:
        return None
    return good[0][1]


def title(c):
    """What a control is called on the page: a choice by what it is about."""
    return c.group if c.kind == "choice" and c.group else c.label


def same(a, b):
    """Two readings of one label? "I accept" is also read as "1 accept"."""
    return qh_pages._same(qh_text.seen_as(a), qh_text.seen_as(b))


def _flag(value):
    """True or False when that is what the value says, else None."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        word = qh_text.plain(value)
        if word in {qh_text.plain(w) for w in YES} | {"true"}:
            return True
        if word in {qh_text.plain(w) for w in NO} | {"false"}:
            return False
    return None


def means(value, text):
    """score() of an option for a value: true is any word for yes."""
    if isinstance(value, bool):
        return max(score(w, text) for w in (YES if value else NO))
    return score(value, text)


def says_option(value, name, option):
    """Is this value the option with words of its list's name: "Window seat"
    for "Window" where the list is called "Kind of seat"?"""
    rest = _stems(value) - SMALL_WORDS - _stems(name)
    return bool(rest) and rest == _stems(option) - SMALL_WORDS


def alike(value, held):
    """Can a text field that shows `held` hold this value? It may show only a
    part of it or write it in its own way, and letters are misread."""
    a, b = qh_text.seen_as(value), qh_text.seen_as(held)
    if len(a) < 4 or not b or a in b or len(b) > 2 and b in a:
        return True  # (one or two letters alone are often read wrong)
    if IS_DATE.match(str(value).strip()):
        one, two = (sorted(int(n) % 100 for n in re.findall(
            r"\d+", str(v))) for v in (value, held))
        if one == two or qh_pages.DATE.match(str(held).strip()) or \
                len(two) == 2 and set(two) <= set(one) and re.search(
                    "[a-z]{3}", str(held).lower()):  # "3 Oct 2026"
            return True
    digits = [re.sub(r"\D", "", str(v)) for v in (value, held)]
    if len(digits[0]) > 2 and digits[0] == digits[1]:
        return True
    n = len(b) + 1
    return any(qh_text.misread(part, b, 0.34 * max(len(part), len(b))) <=
               0.34 * max(len(part), len(b))
               for part in (a, a[:n], a[-n:]))


def _number(value):
    """The number in a text or a value, as text without its unit, or None."""
    if isinstance(value, bool):
        return None
    m = re.fullmatch(r"[^\w\s]{0,2}\s*([-+]?\d+(?:[.,]\d+)*)\s*\D{0,8}",
                     str(value).strip())
    if not m:
        return None
    text = m[1]
    return text[:-2] if re.search(r"\.0$", text) and \
        isinstance(value, float) else text


# -- one look at the window -------------------------------------------------

class View:
    """The window in front at one moment."""

    def __init__(self, full, scale, places, pieces):
        self.full, self.scale, self.places = full, scale, places
        x0, y0, x1, y1 = self.frame = places[0]
        self.pieces = [
            p._replace(x=p.x - x0, y=p.y - y0, words=tuple(
                (t, x - x0, w) for t, x, w in p.words)) for p in pieces
            if x0 <= p.x + p.w / 2.0 < x1 and y0 <= p.y + p.h / 2.0 < y1]
        self._page = None
        self.caret = None  # (box, text, how to read) of the field that was
        #                    typed in last, on the whole picture

    @property
    def page(self):
        if self._page is None:
            x0, y0, x1, y1 = self.frame
            self._page = qh_page.read(self.full[y0:y1, x0:x1], self.pieces,
                                      self.scale)
            if self.caret:
                self._uncover(self._page.controls, *self.caret)
        return self._page

    def _uncover(self, controls, box, text, read):
        """The caret behind the last letter is read together with it, as
        another one or as none: read what this field holds without it."""
        x, y = (int(box[i] + box[i + 2] / 2 - self.frame[i]) for i in (0, 1))
        for n, c in enumerate(controls):
            left, top, w, h = [int(v) for v in c.box]
            if c.kind not in ("text", "number", "list") or not (
                    left <= x <= left + w and top <= y <= top + h):
                continue
            if c.holds not in (text, qh_page.DOTS) and h <= 66 * self.scale:
                left, top = left + self.frame[0], top + self.frame[1]
                part = qh_page.without_caret(
                    self.full[top:top + h, left:left + w], self.scale)
                words = " ".join(p.text for p in sorted(
                    read(part, self.scale), key=lambda p: p.x)
                    if p.conf >= 45) if part is not None else ""
                if words:
                    controls[n] = c._replace(holds=words)
            return

    @property
    def fields(self):
        """What can be set: all but buttons, and with a label."""
        return [c for c in self.page.controls if c.kind not in (
            "button", "row") and qh_text.plain(c.label)]

    def on_screen(self, box, part=0.5):
        """The middle of a box of this view, in screen pixels."""
        x, y, w, h = box
        return (int((self.frame[0] + x + w * part) / self.scale),
                int((self.frame[1] + y + h / 2.0) / self.scale))

    def names(self):
        return [qh_text.plain(c.group + c.label) for c in self.fields]

    def loading(self):
        return not self.fields and says_loading(self.pieces)

    def same_page(self, old):
        """Is it still that page, whatever has been added or filled in?"""
        if (self.frame[2] - self.frame[0], self.frame[3] - self.frame[1]) != (
                old.frame[2] - old.frame[0], old.frame[3] - old.frame[1]):
            return False
        now = {qh_text.plain(p.text) for p in self.pieces}
        first = [p for p in old.page.texts if len(qh_text.plain(p.text)) > 3]
        if first and not LOADING.search(first[0].text) and \
                qh_text.plain(first[0].text) not in now:
            return False
        was = set(old.names())
        if was:
            return len(was & set(self.names())) >= 0.7 * len(was)
        texts = {qh_text.plain(p.text) for p in old.pieces if p.conf > 60}
        return len(texts & now) >= 0.7 * max(1, len(texts))

    def news(self, old):
        """The texts that the old view did not have, as one string."""
        was = {qh_text.plain(p.text) for p in old.pieces}
        held = {qh_text.plain(c.holds) for c in self.page.controls} | {
            qh_text.plain(c.label) for c in self.page.controls}
        return " ".join(p.text for p in sorted(
            self.page.texts, key=lambda p: (p.y // 8, p.x))
            if qh_text.plain(p.text) not in was | held and
            len(qh_text.plain(p.text)) > 2)

    def has(self, words):
        """Is one of these labels in view?"""
        return any(m.rank >= 2 for w in words
                   for m in qh_text.find_words(self.pieces, w))

    def button(self, words):
        """The button with one of these labels, or a link: (words, box)."""
        for w in words:
            found = [c for c in self.page.of("button") if score(w, c.label)
                     >= 4]
            if len(found) == 1:
                return found[0].label, found[0].box
        for w in words:
            found = [p for p in self.page.texts if score(w, p.text) == 5]
            if len(found) == 1:
                p = found[0]
                return p.text, (p.x, p.y, p.w, p.h)
        return None

    def dim(self, box):
        """Are these words paler than most: a control that is greyed out?"""
        rgb = self.full[self.frame[1]:self.frame[3],
                        self.frame[0]:self.frame[2]]
        all_ = sorted(qh_target._contrast(rgb, (p.x, p.y, p.w, p.h))
                      for p in self.pieces if p.conf > 70)
        # a wide button is mostly ground: its words tell
        x, y, w, h = [int(v) for v in box]
        words = [(p.x, p.y, p.w, p.h) for p in self.pieces if
                 x <= p.x + p.w / 2 <= x + w and y <= p.y + p.h / 2 <= y + h]
        return bool(all_) and max(
            qh_target._contrast(rgb, b) for b in words or [(x, y, w, h)]
            ) < 0.55 * all_[len(all_) // 2]

    def again(self, control):
        """The same control in this view, or None."""
        same = [c for c in self.page.controls if c.kind == control.kind and
                qh_text.plain(c.label) == qh_text.plain(control.label) and
                qh_text.plain(c.group) == qh_text.plain(control.group)]
        if not same:  # its label is read a little differently now
            same = [c for c in self.page.controls if c.kind == control.kind
                    and abs(c.box[0] - control.box[0]) < 4 and
                    abs(c.box[1] - control.box[1]) < 4]
        return min(same, key=lambda c: abs(c.box[1] - control.box[1]) +
                   abs(c.box[0] - control.box[0])) if same else None

    def tabs(self):
        """[(words, box, is it the open one?)] of the names that lead to other
        parts of the same window: a row at the top, or a column at the left
        of the fields. The open one comes last."""
        page, scale = self.page, self.scale
        some = [(c.label, c.words or c.box, c.kind == "row")
                for c in page.of("button", "row")] + [
            (p.text, (p.x, p.y, p.w, p.h), False) for p in page.texts +
            page.rows if p.conf > 60 and p.h <= 24 * scale]
        some = [s for s in some if 2 <= len(s[0]) <= 28 and
                len(s[0].split()) <= 4 and not s[0].rstrip().endswith(
                    (":", "?", ".", "!")) and
                not qh_moves.CAREFUL.search(s[0])]
        fields = [c.words or c.box for c in self.fields]
        top = min([f[1] for f in fields] or [1e9])
        left = min([min(c.box[0], (c.words or c.box)[0])
                    for c in self.fields] or [1e9])
        best = []
        for s in some:
            y = s[1][1] + s[1][3] / 2.0
            row = sorted((o for o in some if abs(
                o[1][1] + o[1][3] / 2.0 - y) <= 5 * scale),
                key=lambda o: o[1][0])
            if y < top and len(row) >= 3 and y <= 130 * scale and not any(
                    qh_text.plain(o[0]) in MENUS for o in row) and \
                    all(b[1][0] - a[1][0] - a[1][2] <= 60 * scale
                        for a, b in zip(row, row[1:])) and \
                    len(row) > len(best):
                best = row
        if not best:
            for s in some:
                column = sorted((
                    o for o in some if abs(o[1][0] - s[1][0]) <= 4 * scale
                    and o[1][0] + o[1][2] < left), key=lambda o: o[1][1])
                if len(column) >= 3 and all(
                        b[1][1] - a[1][1] <= 64 * scale
                        for a, b in zip(column, column[1:])) and \
                        len(column) > len(best):
                    best = column
        best = best or self.in_title_bar()
        # the one that is open looks different: it comes last
        rgb, looks = self.full, []
        for s in best:
            x, y = self.frame[0] + int(s[1][0]), self.frame[1] + int(s[1][1])
            part = rgb[y:y + int(s[1][3]), x:x + int(s[1][2])].astype(int)
            looks.append(tuple(sorted(part.reshape(-1, 3).tolist())[
                len(part.reshape(-1, 3)) // 2]) if part.size else (0, 0, 0))
        off = [sum(max(abs(a - b) for a, b in zip(p, q)) for q in looks)
               for p in looks]
        most = sorted(off)[-2:]
        odd = off.index(most[1]) if len(most) > 1 and \
            most[1] > most[0] + 6 else None
        chosen = [i for i, s in enumerate(best) if s[2]]
        if chosen:
            odd = chosen[0]
        out = [(s[0], s[1], i == odd) for i, s in enumerate(best)]
        return sorted(out, key=lambda t: t[2])

    def in_title_bar(self):
        """The names of tabs in the bar at the very top of the window, with
        room between them and often a picture before each: exactly one of
        them has a ground of its own. (Not a row of links in a web page:
        those lead away from what was filled in.)"""
        import numpy as np
        scale, row = self.scale, []
        pieces = [(p, -4 * scale) for p in self.page.texts + self.page.rows]
        for c in self.page.of("button"):
            pieces.append((qh_text.Piece(c.label, *(c.words or c.box), 99, ()),
                           4 * scale if c.words in (None, c.box) else
                           -4 * scale))
        for p, off in pieces:
            words = p.text.split()
            while words and len(words[0]) <= 2 and not words[0].isalnum():
                words.pop(0)  # the picture, read as signs
            name = " ".join(words)
            if p.y + p.h <= 60 * scale and p.conf >= 45 and \
                    3 <= len(name) <= 28 and len(words) <= 4 and \
                    not qh_moves.CAREFUL.search(name):
                y = self.frame[1] + int(p.y + off)
                x = self.frame[0] + int(p.x)
                strip = self.full[max(0, y - 1):y + 1, x:x + int(p.w)]
                if strip.size:
                    row.append((name, (p.x, p.y, p.w, p.h), np.median(
                        strip.reshape(-1, 3), axis=0)))
        row.sort(key=lambda o: o[1][0])
        for i in range(len(row)):
            some = [row[i]]
            for o in row[i + 1:]:
                last = some[-1][1]
                if o[1][0] - last[0] - last[2] > 90 * scale or \
                        abs(o[1][1] + o[1][3] / 2.0 - last[1] - last[3] / 2.0
                            ) > 5 * scale:
                    break
                some.append(o)
            while len(some) >= 3:
                usual = np.median([o[2] for o in some], axis=0)
                odd = [o for o in some if abs(o[2] - usual).max() > 6]
                if len(odd) == 1:
                    return [(name, box, o is odd[0]) for o in some
                            for name, box in [o[:2]]]
                some.pop()
        return []

    def cut_off(self):
        """Does the page fill the window down to its last row of buttons, so
        that there may be more below?"""
        end = self.frame[3] - self.frame[1]
        last = max([c.box[1] for c in self.page.of("button")] or [0])
        rest = [c.box for c in self.page.controls if c.kind != "button" or
                c.box[1] < last - 6] + [(p.x, p.y, p.w, p.h)
                                        for p in self.page.texts
                                        if p.y < last or p.y > last + 40]
        bottom = max([b[1] + b[3] for b in rest] or [0])
        if last > 0.6 * end and last >= bottom - 4:
            end = last
        return bottom > end - 34 * self.scale


# -- the work ---------------------------------------------------------------

class Filler:
    """hands: the qwen_hands module (click_at, tool_press, tool_type_text,
    finder...); ahead: the words that the plan clicks next; maps: a
    qh_pages.Maps, or None; last: nothing comes after it in the plan."""

    def __init__(self, hands, ctx, entries, forward=None, ahead=None,
                 maps=None, last=False):
        self.h, self.ctx, self.f = hands, ctx, hands.finder(ctx)
        self.entries, self.ahead, self.maps = entries, ahead, maps
        self.book, self.page_id, self.been = None, None, set()
        self.forward, self.last = forward, last
        self.notes, self.pages = [], []
        self.used, self.scrolled, self.opened = set(), set(), set()
        self.asked = {}     # lists that were opened only to see what is in
        self.left = {}      # page: what was left as it was
        self.new = []       # fields that came up and have no value
        self.weak = []      # what was not named by its whole label
        self.unread = []    # values that no picture has shown in place yet
        self.titles = set()  # what has a value now
        self.seen = []      # (page, field) of all pages
        self.tab_of = {}    # page: the tab it was on
        self.later = self.sure = False  # weak matches wait for other tabs
        self.set_here = set()
        self.home = False   # is the tab in front the one that is meant?
        self.tab = self.home_tab = ""  # the names of the open one and of that
        self.view = self.typed = self.refused = self.caret = None
        self.offers = {}    # {field: (control, value, what it suggested)}
        if maps:
            self.book = self.learned(maps.of, ctx)

    def learned(self, what, *more):
        """Tell or ask the map; that never gets in the way of the work."""
        try:
            return what(*more)
        except Exception as e:
            self.h.log("pages: %r" % e)
            self.book = None
            return None

    # looking

    def look(self):
        while not self.ctx.get("stopped"):
            view = View(*self.f.shot(), self.f.pieces)
            view.caret = self.caret
            self.view = view
            if not self.unlisted(view.full):
                return view
        raise Stuck("stopped")

    def unlisted(self, full=None):
        """The list of suggestions that a field opens while one types in it
        hides what stands below, and takes the next click. True when there
        was one, and it is closed now. full: a picture to look at first."""
        field = qh_suggest.valid(self.f, self.ctx)
        if field is None or full is not None and not qh_suggest.restless(
                self.f, field, qh_suggest.Glance(self.f, field, full)):
            return False
        found = qh_suggest.in_the_way(self.f, self.ctx)
        if found is None:
            return False
        if found.field is not field:  # the one before, and it goes there
            self.caret = None
            return qh_suggest.close(self.h, self.ctx, self.f, found)
        rows = self.rows((found.rows,))
        same = [p for p, text in rows if score(field.text, text) == 5]
        if any(score(w, t) >= 4 for w in self.ahead or () for _, t in rows):
            closed = False  # the plan takes one of them next
        elif len(same) == 1 and all(qh_suggest.about(
                field.text, [p]) for p, _ in rows):
            closed = self.take(found, same[0])
        else:
            if getattr(field, "of", None):
                mark, control = field.of
                self.offers[mark] = control, field.text, [t for _, t in rows]
            closed = qh_suggest.close(self.h, self.ctx, self.f, found)
        if not closed:
            field.fine = field.seen
        return closed

    def take(self, found, row):
        """Click a row of an open list of suggestions; True once it is
        closed."""
        scale = self.f.entered.scale
        failure = self.h.click_at(self.ctx, [(
            int((row.x + row.w / 2.0) / scale),
            int((row.y + row.h / 2.0) / scale))])
        if failure:
            raise Stuck(self.h._text_of(failure).rstrip("."))
        self.caret = self.typed = None
        self.f.entered.text = row.text
        return qh_suggest.gone(self.f, self.ctx, found)

    def moved(self, a, b):
        """How many squares of the window differ between two views."""
        cells = self.f._changed(a.full, b.full)
        return 1e9 if cells is None or a.places != b.places else \
            qh_target._share(cells, b.places)[0]

    def still(self, react_s=0.0):
        """The view once the window stands still, and the last action has
        shown its effect or had react_s for it."""
        f, last = self.f, None
        start = since = f.clock()
        while True:
            view, now = self.look(), f.clock()
            if last is None or self.moved(last, view) > qh_target.CARET:
                since = now
            last = view
            reacted = not react_s or now - f.acted >= react_s or \
                f.before is None or f.before.shape != view.full.shape or \
                bool(f._changed(f.before, view.full).any())
            if reacted and now - since >= 0.05 or \
                    now - start >= qh_target.WAIT_S:
                return view
            f.nap(0.03)

    def arrive(self, old, wait_s=NOTHING_S):
        """After a click: ("new", view) as soon as another page is in view,
        ("same", view) when the old one says something new, ("none", view)
        when nothing happened. The page may still be moving: press() looks
        before it clicks, and nothing is given up before it stands still."""
        f, start, told = self.f, self.f.clock(), None
        while True:
            view, now = self.look(), f.clock()
            if old is None or not view.same_page(old):
                if view.loading():
                    limit = qh_target.WAIT_S
                elif not view.page.controls:
                    limit = BARE_S
                else:
                    return "new", view
                if now - start >= limit:
                    return "new", view
            else:
                news = view.news(old)
                if news and not LOADING.search(news):
                    if now - start >= qh_target.WAIT_S:
                        return "same", view  # a clock, say: it never stops
                    if told != news:
                        told, since = news, now
                    elif now - since >= MESSAGE_S:
                        return "same", view
                elif now - start >= (qh_target.WAIT_S if news else wait_s):
                    return "none", view
            f.nap(0.05)

    # acting

    def press(self, view, control, part=0.5, count=1, quick=True, seen=None):
        """Click a control of this view, or where it has moved to since; the
        view in which it was clicked."""
        name = "%r" % control.label
        for _ in range(5):
            if self.click(view, control.box, control.words or control.box,
                          part, count, quick, seen):
                return view
            seen = None
            view = self.still()
            control = view.again(control)
            if control is None:
                break
        raise Gone("%s went away before it could be clicked" % name)

    def click(self, view, box, words=None, part=0.5, count=1, quick=True,
              seen=None):
        """Click the middle of a box. False, and no click, when these words
        do not stand there any more just before the button goes down."""
        at, moved, listed = view.on_screen(box, part), [], []

        def check(ctx):
            failure = self.h.still_in_front(ctx)
            if not failure and (qh_suggest.astray(self.f, ctx) or
                                qh_suggest.in_the_way(self.f, ctx,
                                                      sure=not quick)):
                listed.append(True)
                failure = self.h.err_result("a list is open")
            elif not failure and words is not None and not (
                    self.stands(view, words) and
                    (words is box or self.shows(view, box, at))):
                moved.append(True)
                failure = self.h.err_result("moved")
            self.patch = self.part(view, box)
            return failure
        qh_suggest.leave(self.f, self.ctx)
        for _ in range(4):
            del listed[:]
            self.f.note(at, quick=quick,
                        seen=view.full if seen is None else seen)
            failure = self.h.click_at(
                self.ctx, [at], "left", count, 0 if quick or
                self.ctx.get("fake") is not None else 0.015, check)
            if not listed:
                break
            if qh_suggest.astray(self.f, self.ctx) and \
                    not qh_suggest.put_right(self.h, self.ctx, self.f):
                # what each field holds is looked at in the end, see wrong()
                qh_suggest.given_up(self.f, self.ctx)
            self.unlisted()
            self.f.tidy = self.f.grab()[0]
        self.caret = None
        if moved:
            return False
        if failure:
            raise Stuck(self.h._text_of(failure).rstrip("."))
        if self.ctx.get("fake") is None:
            self.ctx["pointer"].move(*at)  # pushes the release out, see
            #                                enter_field() in qwen_hands.py
        self.h.note_focus(self.ctx)
        self.ctx["_acts"] = self.ctx.get("_acts", 0) + 1
        return True

    def part(self, view, box, more=0):
        """The picture of now of a box of this view."""
        x, y, w, h = box
        scale = view.scale
        rect = [max(0, int((view.frame[0] + x) / scale) - more),
                max(0, int((view.frame[1] + y) / scale) - more),
                int(w / scale) + 2 * more, int(h / scale) + 2 * more]
        return self.f.grab(rect)[0]

    def stands(self, view, box):
        """Do the words of this box look as they did? The ground may be
        another by now, with the pointer over it."""
        import numpy as np
        x, y, w, h = [int(v) for v in box]
        x, y = x + view.frame[0], y + view.frame[1]
        now = self.part(view, (x - view.frame[0], y - view.frame[1], w, h))
        was = view.full[y:y + h, x:x + w]
        h, w = min(now.shape[0], was.shape[0]), min(now.shape[1],
                                                    was.shape[1])
        a, b = (p[:h, :w].astype(np.float32).mean(axis=2) for p in (now, was))
        if not a.size or a.std() < 2 or b.std() < 2:
            return bool(a.size) and abs(a - b).mean() < 12
        a, b = a - a.mean(), b - b.mean()
        return abs(float((a * b).mean() / (a.std() * b.std()))) > 0.75

    def shows(self, view, box, at):
        """Do the sides of this field still show where it is to be clicked,
        or does something lie on top of it?"""
        x, y, w, h = [int(v) for v in box]
        middle = int(at[0] * view.scale) - view.frame[0]
        x0 = max(x - 3, middle - int(40 * view.scale), 0)
        x1 = min(x + w + 3, middle + int(40 * view.scale))
        y = max(0, y - 3)
        now = self.part(view, (x0, y, x1 - x0, h + 6))
        y += view.frame[1]
        x0 += view.frame[0]
        was = view.full[y:y + now.shape[0], x0:x0 + now.shape[1]]
        return qh_suggest.sides(was, now[:was.shape[0]], view.scale) == 2

    def took(self, view, box, wait_s=REACT_S):
        """Wait until the click shows on what was clicked: what it changes
        elsewhere is drawn with it, or right after."""
        end = self.f.clock() + wait_s
        while self.f.clock() < end and not self.ctx.get("stopped"):
            now = self.part(view, box)
            if now.shape != self.patch.shape or (abs(
                    now.astype(int) - self.patch) > 24).any(
                        axis=2).mean() > 0.015:
                return
            self.h.pause(self.ctx, 0.008)

    def written(self):
        """Wait until the text that was typed last is drawn."""
        if not self.typed:
            return
        (view, box), self.typed = self.typed, None
        self.took(view, box)
        end, was = self.f.clock() + 0.3, None
        while self.f.clock() < end and not self.ctx.get("stopped"):
            now = self.part(view, box)
            if was is not None and (now != was).any(axis=2).mean() < 0.004:
                return
            was = now
            self.h.pause(self.ctx, 0.02)

    def key(self, keys):
        failure = self.h.tool_press({"keys": keys, "look_after": False,
                                     "hold_ms": 0}, self.ctx)
        if failure.get("isError"):
            raise Stuck(self.h._text_of(failure).rstrip("."))

    def write(self, text):
        failure = self.h.tool_type_text({"text": text, "look_after": False},
                                        self.ctx)
        if failure.get("isError"):
            raise Stuck(self.h._text_of(failure).rstrip("."))

    def search(self, word):
        """Type the start of an option into an open list. That is no secret:
        the list itself says it."""
        was = set(self.maps.private) if self.maps else None
        self.write(word)
        if self.maps:
            self.maps.private &= was

    def retype(self, text):
        """Put a text in place of what the focused field holds."""
        self.key("super+a" if self.h.sys.platform == "darwin" else "ctrl+a")
        if text:
            self.write(text)
        else:
            self.key("Delete")

    # which control is meant

    def options(self, view, entry):
        """[(score, [(control, value)])] of what this entry may mean here."""
        value, flag, out = entry.value, _flag(entry.value), []
        items = value if isinstance(value, list) else [value]
        groups = {}
        for c in view.page.controls:
            if c.group and c.kind in ("tick", "choice", "button"):
                groups.setdefault((c.kind, c.group), []).append(c)
            if c.kind in ("button", "row") or not qh_text.plain(c.label):
                continue
            s = max(score(w, c.label) for w in entry.words)
            if not s:
                continue
            named = self.named_with(entry, c.label, self.offers_of(
                view, c)) if flag and c.kind == "list" and s < 4 else None
            if named:
                out.append((3, [(c, Maybe(named[0]))]))
            elif c.kind in ("tick", "switch"):
                if flag is not None:
                    out.append((s, [(c, flag)]))
            elif c.kind == "choice":
                if flag:
                    out.append((s, [(c, True)]))
                elif flag is None and not c.group and says_all(
                        entry.words, items[0], c.label):
                    out.append((4, [(c, True)]))
            elif c.kind in ("number", "counter"):
                if len(items) == 1 and _number(items[0]) is not None:
                    out.append((s, [(c, _number(items[0]))]))
            elif isinstance(value, bool):  # a list that offers yes and no
                if c.kind == "list" and s >= 4:
                    out.append((s, [(c, value)]))
            elif len(items) == 1:
                out.append((s, [(c, str(items[0]))]))
        for (kind, name), some in groups.items():
            if kind == "button" and (len(some) < 2 or any(
                    qh_moves.CAREFUL.search(c.label) for c in some)):
                continue
            s = max(score(w, name) for w in entry.words)
            sets = []
            if flag and kind == "choice":
                for o in self.named_with(entry, name, [
                        c.label for c in some])[:1]:
                    out.append((4, [(next(c for c in some if c.label == o),
                                     True)]))
            for item in items:
                one = _one([(means(item, c.label), c) for c in some],
                           4 if isinstance(item, bool) else 2)
                sets.append((one, True))
            if not s or not all(c for c, _ in sets):
                continue
            if kind == "tick" and isinstance(value, list):
                sets += [(c, False) for c in some
                         if c.on and c not in [t for t, _ in sets]]
            out.append((s, sets))
        if not out and flag is None:
            # the value alone: {"Trip": "One way"} for a button "One way"
            near = any(score(w, p.text) >= 3 for w in entry.words
                       for p in view.page.texts)
            sets = [_one([(score(item, c.label), c) for c in
                          view.page.of("choice", "tick")],
                         2 if near else 4) for item in items]
            if all(sets):
                same = all(score(i, c.label) == 5
                           for i, c in zip(items, sets))
                out.append((4 if near and same else 3 if near or same else 1,
                            [(c, True) for c in sets]))
        return out

    @staticmethod
    def named_with(entry, name, offers):
        """What is meant by "Dark theme": yes where "Theme" offers "Dark":
        [option]. offers None: not known, so what is left of the words."""
        out, name = [], _stems(name) - SMALL_WORDS
        for w in entry.words:
            rest = _stems(w) - SMALL_WORDS - name
            if name and rest and name < _stems(w):
                out += [o for o in offers if _stems(o) - SMALL_WORDS == rest] \
                    if offers is not None else [" ".join(
                        t for t in re.findall(r"\w+", w) if _stems(t) & rest)]
        return out[:1]

    def offers_of(self, view, control):
        """The options of a list as far as they are known, or None."""
        seen = self.asked.get(self.mark(view, control))
        if seen is None and self.book and self.page_id is not None:
            seen = next((f["options"] for f in self.book.pages[self.page_id][
                "fields"].values() if f["options"] and not f["more"] and
                score(f["label"], control.label) == 5), None)
        return seen

    def matches(self, view, tried):
        """[(entry, [(control, value)], score)] for this page, in reading
        order; each control for one entry only."""
        found, fits, tabs = [], [], view.tabs()
        for entry in self.entries:
            if entry.done or id(entry) in tried:
                continue
            least = self.least(entry, tabs)
            some = [o for o in self.options(view, entry) if o[0] >= least
                    and not any(self.mark(view, c) in self.used
                                for c, _ in o[1])] if least < 9 else ()
            if some:
                best = max(s for s, _ in some)
                fits.append((entry, best, [o for o in some if o[0] == best]))
        self.tab = next((t[0] for t in tabs if t[2]), "")
        if self.tab:
            self.tab_of[len(self.pages)] = self.tab
        if tabs and len(self.pages) == 1 and any(f[1] >= 4 for f in fits):
            self.home, self.home_tab = True, self.tab
        for entry, best, some in fits:
            if len(some) > 1 and entry.section:
                some = self.under(view, entry.section, some)
            if best < 4 and self.waits(entry, best, view, tabs, some):
                continue
            if len(some) > 1:
                entry.why = "fits %d things here: %s" % (len(some), ", ".join(
                    "%r" % title(o[1][0][0]) for o in some))
                continue
            found.append((entry, some[0][1], best))
        found.sort(key=lambda f: -f[2])
        if found and found[0][2] >= 4:  # they may bring up what fits better
            found = [f for f in found if f[2] >= 4]
        taken, out = set(), []
        for entry, sets, s in found:
            marks = {self.mark(view, c) for c, _ in sets}
            if marks & taken:
                entry.why = "fits only %r, which another value has" % \
                    sets[0][0].label
                continue
            taken |= marks
            out.append((entry, sets, s))
        out.sort(key=lambda f: ((f[1][0][0].words or f[1][0][0].box)[1] //
                                int(12 * view.scale), f[1][0][0].box[0]))
        return out

    def least(self, entry, tabs):
        """How well a field has to fit here. What was told for another tab
        fits nothing before that one was seen, and then only its own name."""
        mine = [t for t in tabs if entry.section and
                score(entry.section, t[0]) >= 4]
        if len(mine) != 1 or mine[0][2] or not any(t[2] for t in tabs):
            return 1
        return 4 if mine[0][0] in self.tab_of.values() else 9

    def strays(self):
        """The tabs that have the field of a value that was told for another
        one."""
        return {self.tab_of.get(page) for page, c in self.seen
                for e in self.wanted() if e.section and max(
                    score(w, n) for w in e.words
                    for n in (c.label, title(c))) >= 4} - {None}

    def meant(self, entry, control):
        """Is the tab in front the place for a label that says less than the
        field's, or that names this tab ("Name of the guest network" on
        "Guests")? Yes when the plan went there by name, or when another
        value of the same step fits there for sure."""
        have, tab = _stems(title(control)), _stems(self.tab) - SMALL_WORDS
        return self.home and len(self.pages) == 1 and any(
            w <= have or tab and tab <= w for w in (
                _stems(w) - SMALL_WORDS for w in entry.words))

    def waits(self, entry, s, view, tabs, some):
        """This field has only some of the words. Is there a better place for
        the value, known or likely? Then it is not set here."""
        if len(some) == 1 and self.meant(entry, some[0][1][0][0]) or \
                entry.section and any(t[2] and score(
                    entry.section, t[0]) >= 4 for t in tabs):
            return False  # it was told that it is on this tab
        if self.book and any(
                n != self.page_id and n not in self.been and
                self.book.has(n, entry.words, 4, self.session())
                for n in range(len(self.book.pages))):
            return True
        closed = [t for t in tabs if not t[2]]
        if s > 2 or not closed:
            return False
        if self.sure:  # all were seen: where it fits best
            return self.better(entry, [title(o[1][0][0]) for o in some])
        here = set().union(*(_stems(title(o[1][0][0])) for o in some))
        more = set().union(*map(_stems, entry.words)) - here - SMALL_WORDS
        if any(_stems(t[0]) & more for t in closed) or \
                not view.button(NEXT) and any(
                    qh_text.plain(t[0]) not in self.opened for t in closed):
            self.later = True  # "Password for guests": the tab "Guests"
            return True
        return False

    def better(self, entry, here):
        """Does another field that was seen fit better than these here, or
        just as well? The tab the plan went to wins then, if any."""
        home = bool(self.home and self.tab == self.home_tab)
        mine = max(overlap(entry.words, t) for t in here)
        for page, c in self.seen:
            fits, there = overlap(entry.words, title(c)), \
                self.home and page == 1
            if fits < mine - 0.05 or self.has_value(c) or any(
                    same(title(c), t) for t in here):
                continue
            if fits > mine + 0.05 or there > home:
                return True
            if there == home:
                entry.why = "fits %r and %r alike" % (here[0], title(c))
                return True
        return False

    def session(self):
        """What was set since the server started: {(book, page, kind,
        label)}"""
        return self.maps.set_here if self.maps else self.set_here

    def has_value(self, c):
        """Was a field of this name set, in this step or before it?"""
        return any(same(title(c), t) for t in self.titles) or any(
            k[0] == id(self.book) and same(k[3], title(c))
            for k in self.session())

    def mark(self, view, c):
        return (len(self.pages), c.kind, qh_text.plain(c.group),
                qh_text.plain(c.label), c.box[1] // 6 if not
                qh_text.plain(c.label) else 0)

    def under(self, view, section, some):
        """Those that stand below the heading of that name."""
        heads = [p for p in view.page.texts if score(section, p.text) >= 3]
        if len(heads) != 1:
            return some
        below = [o for o in some if o[1][0][0].box[1] >= heads[0].y]
        return sorted(below, key=lambda o: o[1][0][0].box[1])[:1] or some

    # one page

    def fill_page(self, view):
        """Set all that has a value here; the view after that."""
        tried, here, first, was = set(), [], True, view.names()
        while True:
            opens = False  # may what was done bring up more fields?
            some = self.matches(view, tried)
            for entry, sets, s in some:
                control = sets[0][0]
                try:
                    if control.kind == "text" and control.holds in (
                            "", qh_page.DOTS) or control.kind == "number":
                        self.type_in(view, *sets[0])
                    else:
                        opens = self.operate(view, entry, sets) or opens
                except Gone:  # further down by now, or in another place
                    entry.tries += 1
                    if entry.tries > 3:
                        raise
                    opens = True
                    break
                tried.add(id(entry))
                self.did(view, here, entry, sets, s)
            if not some and not first:
                break
            first = False
            # give up a value here only when the page stands still
            view = self.still() if self.wanted() and (opens or not some) \
                else self.look() if some else view
        view = self.checked(view, here)
        self.unread = []

        def came(view):
            return [(self.mark(view, c), c)
                    for c, name in zip(view.fields, view.names())
                    if name not in was and here and not self.is_used(view, c)
                    and not any(abs(len(name) - len(w)) < 2 and
                                qh_text.misread(w, name, 2) <= 2
                                for w in was)]
        new = came(view)
        if new:  # or was it something on its way to its place?
            self.f.nap(0.25)
            view = self.look()
            new = came(view)
        self.new += new
        if new and self.by_value(view, [mark for mark, _ in new]):
            return self.fill_page(self.view)
        return view

    def is_used(self, view, c):
        """Was this control set, or another one of the same choice?"""
        return self.mark(view, c) in self.used or c.kind == "choice" and any(
            self.mark(view, o) in self.used for o in view.fields
            if o.kind == "choice" and o.group == c.group)

    def did(self, view, here, entry, sets, s):
        entry.done, entry.why = True, None
        here.append((entry, sets))
        if all(c.on is not None or c.kind in ("text", "number", "list",
                                              "counter") for c, _ in sets):
            self.unread.append(entry)
        for control, _ in sets:
            self.used.add(self.mark(view, control))
            self.titles.add(title(control))
        if s <= 3 and not self.meant(entry, sets[0][0]):
            self.weak.append((entry, sets[0][0], s, len(self.pages)))

    def type_in(self, view, control, value):
        """Type into a field; False when it already holds that."""
        if control.holds and (control.kind == "number" and _number(
                control.holds) == value or control.holds.strip() == value):
            return False
        if control.box[3] <= 66 * view.scale:
            value = " ".join(str(value).split("\n"))
        view = self.press(view, control, 0.35)
        self.put(view, view.again(control) or control, value)
        return True

    def put(self, view, control, value):
        """Type this into a field, which has the keyboard now."""
        box = control.box
        self.typed = view, box
        place = (box[0] + view.frame[0], box[1] + view.frame[1]) + \
            tuple(box[2:])
        qh_suggest.enter(self.f, self.ctx, place, view.full, view.scale)
        self.f.entered.of = self.mark(view, control), control
        try:
            self.retype(value)
        except self.h.Paused:  # what it has got may have opened a list
            qh_suggest.typed(self.f, self.ctx, str(value)[:getattr(
                self.ctx.get("_sent"), "typed", 0)])
            raise
        qh_suggest.typed(self.f, self.ctx, value)
        self.caret = place, str(value).strip(), self.f.reader.read

    def operate(self, view, entry, sets):
        """Set what is not simply typed. True when something was changed that
        may bring up more on the page."""
        changed = False
        for c, value in sets:
            if c.kind in ("tick", "switch", "choice", "button"):
                if c.on is not value or c.on is None:
                    changed = True
                    self.took(self.press(view, c), c.box)
            elif c.kind == "counter":
                self.count(view, c, int(float(value)), entry)
            elif not (c.kind == "list" and means(value, c.holds) == 5 or
                      c.kind == "text" and c.holds.strip() == value):
                self.choose(view, c, value, entry)
                changed = True
        return changed

    def count(self, view, control, wanted, entry):
        """Press + or - until the number is right."""
        for _ in range(8):
            now = _number(control.holds)
            if now is None or int(float(now)) == wanted:
                return
            now = int(float(now))
            if abs(wanted - now) > 200:
                break
            clicked = self.click(
                view, control.parts[wanted > now], control.words,
                count=abs(wanted - now))
            view = self.still(REACT_S)
            new = view.again(control)
            if new is None or clicked and new.holds == control.holds:
                break
            control = new
        raise Stuck("%s stays at %s" % (entry.name, control.holds))

    # lists

    def popup(self, view, box, wait_s):
        """[Piece] in screen order of the list that the click on `box` has
        opened, and its rectangle in picture pixels; None: none opened."""
        import numpy as np
        f, cell = self.f, qh_target.CELL
        x0, y0 = view.frame[0] + box[0], view.frame[1] + box[1]
        x1, y1 = x0 + box[2], y0 + box[3]
        reach, far = int(40 * view.scale), 0.7 * box[3] + cell
        start = f.clock()
        while True:
            now = self.look()
            if wait_s > SECRET_S and _caret(*(
                    p[y0:y1, x0:x1] for p in (f.before, now.full))):
                wait_s = SECRET_S  # it can be typed in: only a tooltip comes
            cells = f._changed(f.before, now.full)
            area = None
            if cells is not None and cells.any():
                seeds = np.zeros_like(cells)
                seeds[max(0, (y0 - reach) // cell):(y1 + reach) // cell + 1,
                      max(0, (x0 - reach) // cell):(x1 + reach) // cell
                      + 1] = True
                got = qh_target.grown_from(cells, seeds)
                ys = np.flatnonzero(got.any(axis=1))
                xs = np.flatnonzero(got.any(axis=0))
                if len(ys):
                    area = (int(xs[0]) * cell, int(ys[0]) * cell,
                            (int(xs[-1]) + 1) * cell,
                            (int(ys[-1]) + 1) * cell)
            if area and (area[3] > y1 + far or area[1] < y0 - far):
                # what is not new belongs to the page around it, and the rows
                # of a list begin below or above the field, not beside it
                some = [p for p in f.pieces if
                        area[1] <= p.y + p.h / 2.0 <= area[3] and
                        x0 - reach <= p.x < x1 and
                        (p.conf >= 40 or len(qh_text.plain(p.text)) > 2) and
                        p.w >= 0.2 * p.h * len(p.text) and self.is_new(now, p)]
                own = [p for p in some if y0 <= p.y + p.h / 2.0 <= y1]
                some = [p for p in some if p not in own or not any(
                    q.text == p.text and q not in own for q in some)]
                # a line around a field can be read as a letter too
                if any(len(qh_text.plain(p.text)) > 1 or p.w > 0.5 * p.h
                       for p in some if p not in own) and (
                        len(some) > 1 or f.clock() - start > 0.3):
                    return some, (
                        min([x0] + [p.x for p in some]),
                        min(p.y - p.h // 2 for p in some),
                        max([x1] + [p.x + p.w for p in some]),
                        max(p.y + p.h + p.h // 2 for p in some))
            if f.clock() - start >= wait_s:
                return None
            f.nap(0.03)

    def is_new(self, view, p):
        a = view.full[p.y:p.y + p.h, p.x:p.x + p.w]
        b = self.f.before[p.y:p.y + p.h, p.x:p.x + p.w]
        return a.shape == b.shape and a.size and \
            (abs(a.astype(int) - b) > 24).any(axis=2).mean() > 0.08

    def choose(self, view, control, value, entry):
        """Open a drop-down list and take an option. A field that opens
        nothing is typed into instead."""
        self.written()
        view, control, got = self.unfold(view, control)
        if got is None:
            if isinstance(value, bool):
                raise Stuck("%s is a list that did not open" % entry.name)
            self.put(view, control, value)
            return
        before = self.f.before  # the page without the list
        top = control.box[1] + view.frame[1]
        beside = got[1][1] >= top + control.box[3] - 4 or got[1][3] <= top + 4
        offers, ended = [], False
        for move in ["", "type"] + ["down"] * 25 + ["up"] * 50:
            if move == "down" and ended or \
                    move == "type" and isinstance(value, bool):
                continue
            if move:
                was = move == "type" and self.own(view, control)
                got, more = self.list_on(view, control, got, move, value,
                                         before)
                if move == "type" and beside and self.took_letters(
                        view, control, was) and not (got and any(
                            means(value, t) >= 3 for _, t in self.rows(got))):
                    self.put(view, control, value)  # a line of help, no list
                    return
                if got is None:
                    break  # it has closed
                if not more:
                    if move == "up":
                        break
                    ended = move == "down"
                    continue
            rows = self.rows(got)
            offers += [t for _, t in rows if t not in offers]
            scored = [(means(value, t), p) for p, t in rows]
            pick = _one(scored, 3 if move not in ("", "type") or
                        len(rows) <= 8 else 4)
            if pick is None and len(rows) <= 8:
                pick = _one(scored, 2)
            if pick is None:
                continue
            if self.pick(view, control, got, pick, value, before):
                self.offered(control, offers)
                return
            break
        self.fold(got, control, offers)
        if isinstance(value, Maybe):
            raise Gone("%s has no %r" % (entry.name, value))
        entry.why = "has no %r; it offers: %s" % (
            value if isinstance(value, str) else "yes" if value else "no",
            ", ".join(offers[:40]))
        raise Stuck("%s %s" % (entry.name, entry.why))

    def own(self, view, control):
        """The picture of a field, without its sides."""
        x, y, w, h = control.box
        x, y = x + view.frame[0], y + view.frame[1]
        return self.f.grab()[0][y + 4:y + h - 4, x + 4:x + w - 4]

    def took_letters(self, view, control, was):
        """Did what was just typed go into the field itself?"""
        now = self.own(view, control)
        return now.shape == was.shape and (abs(now.astype(int) - was) > 40) \
            .any(axis=(0, 2)).sum() > 5 * view.scale

    def unfold(self, view, control):
        """Click a list to open it: (view, control, popup() or None)."""
        self.f.quick = False
        view = self.press(view, control, 0.35 if control.kind == "text"
                          else 0.5, quick=False, seen=self.f.grab()[0])
        control = view.again(control) or control
        return view, control, self.popup(
            view, control.box, SECRET_S if control.kind == "text"
            else POPUP_S)

    @staticmethod
    def rows(got):
        """[(Piece, its text)] of an open list, without the ticks and arrows
        that were read as letters."""
        some = [(p, q.text) for p in got[0]
                for q, _ in qh_page._cleaned([p]) if p.conf >= 50 or
                len(qh_text.plain(q.text)) > 3]
        return [(p, text) for p, text in some if not (
            len(qh_text.plain(text)) < 2 and any(
                q.x > p.x and abs(q.y + q.h / 2.0 - p.y - p.h / 2.0) <=
                0.5 * q.h and len(qh_text.plain(t)) > 1 for q, t in some))]

    def pick(self, view, control, got, piece, value, before):
        """Click an option of an open list; False when it went away."""
        def place(p):
            return View(self.view.full, view.scale, view.places, []), (
                p.x - view.frame[0], p.y - view.frame[1], p.w, p.h)
        now, box = place(piece)
        if not self.click(now, box, box, quick=False):
            self.still()  # it was still opening
            got = self.list_on(view, control, got, "", value, before)[0]
            same = [p for p in got[0] if p.text == piece.text] if got else []
            if len(same) != 1:
                return False
            now, box = place(same[0])
            self.click(now, box, quick=False)
        self.took(now, box)
        return True

    def fold(self, got, control, offers):
        """Close an open list again and remember what it offers."""
        if got:
            self.key("Escape")
        self.still(REACT_S)
        self.offered(control, offers)

    def offered(self, control, offers):
        self.asked[self.mark(self.view, control)] = offers
        if self.book:
            self.learned(self.book.offers, self.page_id, control, offers)

    def list_on(self, view, control, got, move, value, before):
        """Look further in an open list: (popup() again, did it change)."""
        if move == "type":
            words = re.findall(r"\w+", value)
            if not words:
                return got, False
            self.search(words[0])
        elif move:
            x0, y0, x1, y1 = got[1]
            pointer = self.ctx["pointer"]
            self.h.may_act(self.ctx)
            pointer.move(int((x0 + x1) / 2 / view.scale),
                         int((y0 + y1) / 2 / view.scale))
            pointer.wheel(-3 if move == "down" else 3)
        if move:
            self.still()
        self.f.before = before
        new = self.popup(view, control.box, SECRET_S)
        return new, bool(new) and [p.text for p in new[0]] != [
            p.text for p in got[0]]

    # did it work

    def checked(self, view, here):
        """Look over what was set on this page; once more what did not take."""
        for entry, sets in here:
            for control, value in sets:
                for turn in range(5):
                    c = view.again(control)
                    wrong = c and self.wrong(view, c, value)
                    if turn == 0 and c and c.kind == "text" and value and \
                            not c.holds:
                        wrong = "stayed empty"  # it may not be drawn yet
                    unseen = not wrong and self.unseen(entry, control, c)
                    if unseen and turn < 2:
                        view = self.still()
                        continue
                    if not wrong or turn == 4 or turn == 3 and \
                            c.kind == "text":
                        break
                    if turn == 1:
                        if c.kind == "text" and not c.holds:
                            self.from_list(view, c, value, entry)
                        elif c.kind in ("text", "number"):
                            now = self.press(view, c, 0.35)
                            self.put(now, now.again(c) or c, value)
                        else:
                            self.operate(view, entry, [(c, value)])
                    view = self.still()  # it may only be drawn late
                if wrong and c.kind in ("tick", "switch", "choice", "number"):
                    entry.done, entry.why = False, wrong
                    raise Stuck("%s %s" % (entry.name, wrong))
                if wrong or unseen:
                    self.notes.append("%s %s" % (entry.name, wrong or unseen))
        return view

    @staticmethod
    def unseen(entry, control, now):
        """Why the picture does not show that this option is chosen, or None.
        now: the same control in the last picture, or None. A guess at an
        option counts as shown only when its label is one: with a sign between
        its words it may be a row of several that was read as one."""
        if control.kind not in ("tick", "switch", "choice", "list"):
            return None
        if now is None or not now.holds if control.kind == "list" else \
                now is None or now.on is None:
            return "was set at %r, but the picture does not show it there" % (
                control.label or title(control))
        asked = entry.words + [str(v) for v in (
            entry.value if isinstance(entry.value, list) else [entry.value])]
        if any(not qh_text.plain(w) for w in now.label.split()) and \
                max(score(w, now.label) for w in asked) <= 2:
            return "was taken for %r: look whether that is the one" % now.label
        return None

    def from_list(self, view, control, value, entry):
        """The field did not keep the text: it may want a choice from the
        list that it opens. Type it once more and take the row that fits."""
        view = self.press(view, control, 0.35)
        self.put(view, view.again(control) or control, value)
        found = qh_suggest.in_the_way(self.f, self.ctx, OFFER_S)
        rows = self.rows((found.rows,)) if found else []
        if not rows:
            return
        row = _one([(score(value, text), p) for p, text in rows], 3)
        if row is None and len(rows) == 1 and found.says:
            row = rows[0][0]
        if row is not None and self.take(found, row):
            return
        qh_suggest.close(self.h, self.ctx, self.f, found)
        entry.done = False
        entry.why = "wants one of its list: " + ", ".join(
            text for _, text in rows[:20])
        raise Stuck("%s %s" % (entry.name, entry.why))

    def wrong(self, view, c, value):
        """What is wrong with a control that was set, or None."""
        if c.kind in ("tick", "switch", "choice"):
            if c.on is not None and c.on != value:
                return "did not get %s" % ("ticked" if value else "unticked")
        elif c.kind == "number":
            got = _number(c.holds)
            if got is not None and re.sub(r"\D", "", got) != \
                    re.sub(r"\D", "", str(value)):
                return "shows %s, not %s" % (c.holds, value)
        elif c.kind == "list":
            if c.holds and means(value, c.holds) < 2 and (
                    isinstance(value, bool) or qh_text.misread(
                        qh_text.seen_as(value), qh_text.seen_as(c.holds),
                        3) > 3):
                return "shows %r" % c.holds
        elif c.kind == "text" and value and not c.holds:
            if self.empty(view, c.box):
                return "stayed empty"
        elif c.kind == "text" and value and c.holds != qh_page.DOTS and \
                c.box[3] <= 66 * view.scale and not alike(value, c.holds):
            return "shows %r" % c.holds
        return None

    def empty(self, view, box):
        """Is nothing at all written in this field?"""
        import numpy as np
        x, y, w, h = [int(v) for v in box]
        x, y = x + view.frame[0], y + view.frame[1]
        part = view.full[y + 5:y + h - 5, x + 6:x + w - 6].astype(np.int16)
        if part.size == 0:
            return False
        middle = np.median(part.reshape(-1, 3), axis=0)
        ink = np.abs(part - middle).max(axis=2) > 40
        return bool(ink.any(axis=0).sum() <= 3)  # only the caret

    # from page to page

    def wanted(self):
        """The values that still have no place."""
        return [e for e in self.entries if e.must and not e.done]

    def finished(self, view):
        if self.wanted():
            return False
        if self.ahead or not self.last:
            return not self.ahead or view.has(self.ahead)
        # on to the end of the form, where the AI sees what is left to do
        return self.scrolled_out(view) and not self.next_button(view)

    def scrolled_out(self, view):
        return len(self.pages) in self.scrolled or not view.cut_off()

    def next_button(self, view):
        """(words, box) of the button that goes on, unless pressing it says
        yes to something."""
        name = view.button(self.forward or NEXT)
        if name and (self.forward or not (
                qh_moves.CAREFUL.search(name[0]) or view.dim(name[1]) or
                any(BINDS.search(p.text) for p in view.page.texts))):
            return name
        return None

    def run(self):
        """Everything; the last view. Stuck when something does not fit."""
        f, old, acted = self.f, None, self.f.acted
        if f.last and f.read_from and f.before is not None and \
                f.clock() - f.acted < 5:
            old = View(f.before, f.whole[1], f.read_from[1], f.pieces)
            old.page  # from before the click that opens the form
        _, view = self.arrive(old)
        self.enter(view)
        self.home = old is not None and any(
            qh_text.plain(t[0]) == f.last[0] for t in view.tabs())
        if self.book:
            self.learned(self.maps.arrived, self.book, self.page_id, acted)
        for _ in range(MAX_MOVES):
            view = self.fill_page(view)
            self.leave(view)
            if self.finished(view):
                break
            new = self.go_on(view)
            if new is None and self.by_value(view):
                new = self.view
            if new is None:
                break
            view = new
        return view

    def enter(self, view):
        self.pages.append(view)
        if self.book:
            self.page_id = self.learned(self.book.saw, view.page)
            self.been.add(self.page_id)

    def leave(self, view):
        """Remember what a page has, and what of it was not touched."""
        if self.book:
            self.page_id = self.learned(self.book.saw, view.page,
                                        self.page_id)
        done = self.session()

        def name(c):
            return (id(self.book), self.page_id, qh_page.sort(c.kind),
                    qh_text.plain(title(c)))
        done.update(name(c) for c in view.fields if self.is_used(view, c))
        self.seen += [(len(self.pages), c) for c in view.fields]
        self.left[len(self.pages)] = [(name(c), c) for c in view.fields]

    def go_on(self, view):
        """The next page, tab or part of the page; None when there is none."""
        step = self.known_way(view) if self.book else None
        if step:
            return step
        if not self.scrolled_out(view):
            new = self.scroll(view)
            if new:
                return new
        if not self.wanted() and not self.ahead:
            name = self.next_button(view)
            return self.press_next(view, *name) if name else None
        name = view.button(self.forward or NEXT)
        if name and (self.forward or not qh_moves.CAREFUL.search(name[0])):
            return self.press_next(view, *name)
        if self.f.clock() - self.f.acted < 0.5:
            self.f.nap(0.25)  # a label may still be on its way to its place
            new = self.look()
            if new.names() != view.names():
                return new
        new = self.other_tab(view)
        if new is None and not self.sure and (self.later or self.strays()):
            self.sure, self.opened = True, set()
            return self.view
        return new or (
            self.scroll(self.view) if len(self.pages) not in self.scrolled
            else None)

    def known_way(self, view):
        """Straight to the nearest page that is known to have a field for one
        of the values, also back to an earlier one; the view there, or None
        when no way is known."""
        book, at, wanted = self.book, self.page_id, self.wanted()
        if at is None or not wanted and not self.ahead or \
                not self.scrolled_out(view) and any(
                    book.has(at, e.words) for e in wanted):
            return None

        def good(n):
            if n in self.been:
                return False
            if wanted:
                return any(book.has(n, e.words) for e in wanted)
            return any(score(w, b["label"]) >= 4 for w in self.ahead or ()
                       for b in book.pages[n]["buttons"].values())
        way = self.learned(book.way, at, good)
        if not way:
            return None
        name = view.button(way[:1])
        if name and qh_text.seen_as(name[0]) == qh_text.seen_as(way[0]):
            return self.press_next(view, *name)
        tab = [t for t in view.tabs() if not t[2] and
               qh_text.seen_as(t[0]) == qh_text.seen_as(way[0])]
        return self.open_tab(view, *tab[0][:2]) if len(tab) == 1 else None

    def by_value(self, view, among=None):
        """The page does not let us go on, or there is no other one, and some
        values have no place: a list that offers just this value may be
        meant, or the only field for a date. True when one was set.
        among: only these, which have come up for what was chosen; the page
        may go on without them, and then it is a long way back."""
        done, more = False, True
        while more and self.wanted():
            more = self.one_by_value(self.view, among)
            done = done or more
        return done

    def one_by_value(self, view, among=None):
        def is_date(c):
            return c.kind == "text" and (
                IS_DATE.match(c.holds.strip()) or
                qh_pages.DATE.match(c.holds.strip()))
        free = [c for c in view.fields if not self.is_used(view, c) and (
            among is None or self.mark(view, c) in among)]
        some = [e for e in self.wanted() if isinstance(e.value, str) and
                _flag(e.value) is None and "@" not in e.value and
                not self.known_elsewhere(e)]
        dates = [e for e in some if IS_DATE.match(e.value.strip())]
        fields = [c for c in free if is_date(c)]
        if len(dates) == len(fields) == 1:
            self.type_in(view, fields[0], dates[0].value)
            return self.guessed(view, fields[0], dates[0], "a date")
        for control in free if some else ():
            mark = self.mark(view, control)
            if control.kind != "list" or mark in self.asked:
                continue
            now, control, got = self.unfold(view, control)
            if got is None:
                self.asked[mark] = []
                continue
            rows = self.rows(got)
            fits = [(e, p, text) for e in some for p, text in rows
                    if score(e.value, text) == 5 or
                    says_option(e.value, title(control), text)]
            offers = [t for _, t in rows]
            if len(fits) == 1 and self.pick(now, control, got, fits[0][1],
                                            fits[0][2], self.f.before):
                self.offered(control, offers)
                return self.guessed(now, control, fits[0][0],
                                    "it offers %r" % fits[0][2])
            self.fold(got, control, offers)
            view = self.view
        return False

    def known_elsewhere(self, entry):
        return self.book is not None and any(
            n != self.page_id and self.book.has(n, entry.words)
            for n in range(len(self.book.pages)))

    def guessed(self, view, control, entry, why):
        self.did(view, [], entry, [(control, None)], GUESS)
        self.notes.append("%s was taken for %r: %s" % (
            entry.name, title(control), why))
        self.still(REACT_S)
        return True

    def press_next(self, view, words, box):
        says = next((p.text for p in view.page.texts
                     if BINDS.search(p.text)), None)
        if says and not self.forward:
            raise Stuck("the page says %r, so %r was not pressed: click it "
                        "if that is wanted" % (says[:160], words))
        if view.dim(box):
            raise Stuck("%r is greyed out" % words)
        view = self.press(view, qh_page.Control("button", words, box),
                          quick=False)
        page = len(self.pages)
        kind, new = self.arrive(view, NOTHING_S if self.refused != page
                                else AGAIN_S)
        if kind != "new":
            news = new.news(view)
            if self.by_value(new):
                self.refused = page
                return self.view
            if kind == "same":
                raise Stuck("the page did not go on after %r and says: %s" % (
                    words, news[:300]))
            raise Stuck("%s after the click on %r" % (
                "nothing happened" if self.refused != page else
                "the page did not go on", words))
        before = self.page_id
        self.enter(new)
        if self.book:
            self.learned(self.book.led, before, words, self.page_id)
        return new

    def scroll(self, view):
        """Further down the same page; None when it does not go further."""
        page = len(self.pages)
        x0, y0, x1, y1 = view.frame
        boxes = [c.box for c in view.page.controls if c.kind != "button"] or [
            c.box for c in view.page.controls]
        if not boxes:
            return None
        # beside the fields: over one of them the wheel changes its value
        right = max(b[0] + b[2] for b in boxes)
        left = min(b[0] for b in boxes)
        x = right + 24 * view.scale if right + 60 * view.scale < x1 - x0 \
            else max(3, left - 10 * view.scale)
        y = (min(b[1] for b in boxes) + max(b[1] + b[3] for b in boxes)) / 2.0
        at = int((x0 + x) / view.scale), int((y0 + y) / view.scale)
        pointer = self.ctx["pointer"]
        self.f.note(at, seen=view.full)
        self.h.may_act(self.ctx)
        pointer.move(*at)
        pointer.wheel(-5)
        new = self.still(0.25)
        if self.moved(view, new) <= 2 * qh_target.CARET:
            self.scrolled.add(page)
            return None
        return new

    def other_tab(self, view):
        """Another tab of the same window that has not been looked at."""
        tabs = view.tabs()
        self.opened.update(qh_text.plain(t[0]) for t in tabs if t[2])
        wanted = [e.section for e in self.wanted() if e.section]
        strays = self.strays() if self.sure else ()
        if strays and not self.later:
            tabs = [t for t in tabs if t[0] in strays]
        tabs.sort(key=lambda t: (t[0] not in strays, not any(
            score(s, t[0]) >= 4 for s in wanted)))
        for words, box, _ in tabs:
            name = qh_text.plain(words)
            if name in self.opened:
                continue
            new = self.open_tab(view, words, box)
            if new:
                return new
            view = self.view  # the one that was open already
        return None

    def open_tab(self, view, words, box):
        """The view of another tab; None when it was the open one."""
        self.opened.add(qh_text.plain(words))
        self.click(view, box, box, quick=False)
        new = self.still(REACT_S)
        if self.moved(view, new) <= 2 * qh_target.CARET or \
                new.names() == view.names():
            return None
        before = self.page_id
        self.enter(new)
        if self.book:
            self.learned(self.book.led, before, words, self.page_id, True)
        return new

    # what to say

    def doubts(self):
        """The values that went into a field which has only some of the words,
        while another one has some of them too: (remarks, mistakes)."""
        out, bad = [], []
        for entry, control, s, page in self.weak:
            if entry.section:
                continue  # it was told where to look
            other = sorted({(-max(score(w, c.label), score(
                w, title(c))), title(c)) for _, c in self.seen
                for w in entry.words if not self.has_value(c)})
            if other and -other[0][0] >= max(4, s + 1):
                bad.append("%s went into %r, but there is %r too: set that, "
                           "and %r back" % (entry.name, title(control),
                                            other[0][1], title(control)))
            elif other and other[0][0] <= -2 and s <= 2:
                out.append("%s was taken for %r, not for %r" % (
                    entry.name, title(control), other[0][1]))
        return out, bad

    def story(self, view):
        """What was done and what is there now, for the AI."""
        done = sum(e.done for e in self.entries)
        text = "filled %d of %d" % (done, len([
            e for e in self.entries if e.must or e.done]))
        if len(self.pages) > 1:
            text += " on %d pages" % len(self.pages)
        done = self.session()
        left = {(name, c.label): qh_page.told(qh_page.Page([c]))
                for n in sorted(self.left) if n != len(self.pages)
                for name, c in self.left[n] if name not in done}
        if left:
            text += "; left as they were: " + " | ".join(left.values())[:500]
        text += "; in view now: " + qh_page.told(view.page)
        some = ["%s: %s" % (label, " / ".join(offers))
                for label, offers in self.listed(view)]
        if some:
            text += "; the lists offer: " + "; ".join(some)[:500]
        return text

    def behind(self):
        """The labels of what can take a value on earlier pages and has
        none."""
        done = self.session()
        return [title(c).strip().rstrip(":") for n in sorted(self.left)
                if n != len(self.pages) for name, c in self.left[n]
                if name not in done and title(c) and
                c.kind in ("text", "number", "list", "counter")]

    def listed(self, view):
        """[(label, options)] of the lists in view that were opened and not
        set."""
        return [(c.label, self.asked[self.mark(view, c)][:20])
                for c in view.fields if self.asked.get(self.mark(view, c)) and
                self.mark(view, c) not in self.used]


LOADING_S = 4.0    # so long a page may take to come
SPARSE = 0.05      # share of the squares of a window that have something in
#                    them: a page with more is not one that only says "Loading"


def says_loading(pieces):
    return any(LOADING.search(p.text) for p in pieces)


def filled(picture, cell):
    """Which squares of a picture have something in them."""
    rows, cols = (n // cell for n in picture.shape[:2])
    a = picture[:rows * cell, :cols * cell].reshape(rows, cell, -1)
    high, low = (x.reshape(rows, cols, cell, 3) for x in (  # rows first: 10
        a.max(axis=1), a.min(axis=1)))                      # times faster
    return (high.max(axis=2).astype(int) - low.min(axis=2)).max(axis=2) > 40


def wait_loaded(f):
    """A window with little more than "Loading\u2026" in it is not what the last
    step was for: wait until that has gone. True when there was something to
    wait for. f: the qh_target.Finder."""
    end, waited, cell, said = f.clock() + LOADING_S, False, 16, None
    while not f.stopped() and f.clock() < end:
        picture, scale = f.grab(f.area())
        if min(picture.shape[:2]) < cell:
            break
        some = picture[::4, ::4].astype(int)
        if said is None or said.shape != some.shape or \
                (abs(some - said) > 40).any(axis=2).sum() > 40:
            if filled(picture, cell).mean() > SPARSE or not says_loading(
                    f.reader.read(picture, scale, f.stopped)):
                break
            said = some  # until something else is there it need not be read
        waited = True
        f.nap(0.1)
    return waited


def _caret(was, now):
    """Has a caret come up in this picture of a field? One line, about as tall
    as a letter, that stands alone."""
    if was.shape != now.shape or min(was.shape[:2]) < 20:
        return False
    new = (abs(now.astype(int) - was) > 40).any(axis=2)[4:-4, 4:-4]
    tall = [x for x in new.any(axis=0).nonzero()[0]
            if new[:, x].sum() >= 0.4 * len(new)]
    if not tall or tall[-1] - tall[0] > 0.12 * len(new):
        return False
    rows = new[:, tall[0]].nonzero()[0]
    return bool(rows[-1] - rows[0] < 1.1 * len(rows))


def shows_effect(f, end):
    """A wait at the end of a plan is for what the last step does. True once
    the window has changed since then, stands still and does not say that it
    is loading; False: wait on. f: the qh_target.Finder."""
    if f.before is None or f.clock() - f.acted > 3:
        return False
    last = since = None
    while f.clock() < end and not f.stopped():
        now, full = f.clock(), f.grab()[0]
        cells = f._changed(last, full) if last is not None else None
        if cells is None or cells.sum() > qh_target.CARET:
            last, since = full, now
        elif now - since >= 0.6:
            cells = f._changed(f.before, full)
            if cells is None or cells.sum() > qh_target.CARET:
                return not says_loading(f.see())
        f.nap(0.08)
    return False


def run(hands, ctx, args):
    """The tool: (True, text, None), or (False, why it stopped, the arguments
    with what has no place yet)."""
    entries = entries_of(args.get("values") or {}) + entries_of(
        args.get("if_there") or {}, must=False)
    if not entries and not ahead_of(ctx):  # else on to the page with that
        raise ValueError('values must be {label: value}, e.g. {"Name": "Ana", '
                         '"Newsletter": false}')
    forward = args.get("next")
    if forward is not None:
        forward = qh_target.as_words(forward)
    filler = Filler(hands, ctx, entries, forward, ahead_of(ctx),
                    hands.maps_do(ctx, "itself"), not ctx.get("_ahead"))
    why, left, fixed = None, [], ctx.pop("_fixed", ())
    try:
        view = filler.run()
        forget_guesses(entries, fixed)
        left = filler.wanted()
        if left:
            why = "not placed: " + "; ".join(
                "%s%s" % (e.name, " (%s)" % e.why if e.why else "")
                for e in left)
    except Stuck as e:
        view, why = filler.view, str(e)
        forget_guesses(entries, fixed)
    except qh_target.NotHere as e:
        view, why = None, str(e)
    except hands.Stopped:  # what is left, for the one who goes on with it
        for e in filler.unread:  # what is there by then is not set again
            e.done = False
        ctx["_left"] = dict(args, values=unplaced(entries, True),
                            if_there=unplaced(entries, False))
        raise
    remarks, mistakes = filler.doubts()
    notes = filler.notes + remarks
    if mistakes and not why:
        why = "; ".join(mistakes)
    new = [c for mark, c in filler.new if mark not in filler.used and
           not filler.has_value(c)]
    if new:
        notes.append("%s came up and has no value yet" % " and ".join(
            qh_page.told(qh_page.Page([c])) for c in new[:6]))
    if ctx.get("stopped"):
        return False, hands.STOP_MESSAGE, args
    text = filler.story(view) if view else ""
    if not why and notes and qh_moves.CAREFUL.search(" ".join(
            filler.ahead or ())):
        return False, "look before %r is clicked: %s. If that is right, " \
            "do(fix=[]) goes on; else do(fix={\"values\": {...}}). %s" % (
                filler.ahead[0], "; ".join(notes), text), {"values": {}}
    if notes:
        ctx.setdefault("_notes", []).extend(notes)
    if not why:
        return True, text, None
    # what was looked for everywhere needs another label; the rest is kept
    left = dict(args, values={} if left else unplaced(entries, True),
                if_there=unplaced(entries, False))
    behind = filler.behind() if view else []
    how = "do(fix={\"values\": {%s}}) is enough" % (
        "\"%s\": ..." % behind[0] if behind else "...")
    if behind:
        how += " and goes back to earlier pages by itself"
    if filler.wanted() and not left["values"]:
        text += ". Give those again with a label that is there: " + how
    elif left["values"]:
        text += ". The other values are kept: " + how
    return False, why + ". " + text, {k: v for k, v in left.items() if v}


def forget_guesses(entries, fixed):
    """A correction gives a value again, under the right label: then it is not
    missing under the one that was guessed before. Only when it is clear
    which: as many of the same value have found their place. fixed: the
    labels of the correction."""
    def said(e):
        value = qh_text.plain({True: YES[0], False: NO[0]}[e.value]
                              if isinstance(e.value, bool) else e.value)
        for words in (YES, NO):
            if value in map(qh_text.plain, words):
                return words[0]
        return value
    found = [said(e) for e in entries if e.done and
             (e.key in fixed or e.section in fixed)]
    left = [(e, said(e)) for e in entries if e.must and not e.done]
    asked = [value for _, value in left]
    for e, value in left:
        if asked.count(value) <= found.count(value):
            entries.remove(e)


def unplaced(entries, must):
    """The entries that are not done, as values again."""
    out = {}
    for e in entries:
        if e.must == must and not e.done:
            (out.setdefault(e.section, {}) if e.section else out)[
                e.key] = e.value
    return out


def ahead_of(ctx):
    """The words that the next step of the plan clicks or fills."""
    for action in ctx.get("_ahead") or ():
        args = action.get("args") or {}
        words = args.get("text") if action.get("tool") in ("click", "wait") \
            else None
        words = words if words is not None else args.get("field")
        try:
            return qh_target.as_words(words) if words is not None else None
        except ValueError:
            return None
    return None
