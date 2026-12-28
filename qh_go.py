"""Learns where buttons lead while the hands work, and walks there again: the
books (qh_moves) of the programs, kept per program and version, and the fast
reader (qh_tree) that tells which view is up. It never acts by itself: walk()
is given the press."""

import hashlib
import os
import re

import qh_moves
import qh_read
import qh_views


def version_of(pid, proc="/proc"):
    """Changes when the program does: its file, and for a script the script's
    too. "" when it cannot be told."""
    marks = []
    try:
        exe = os.stat("%s/%d/exe" % (proc, pid))
        marks.append((exe.st_size, int(exe.st_mtime)))
        with open("%s/%d/cmdline" % (proc, pid), "rb") as f:
            words = f.read().split(b"\0")[1:4]
        cwd = os.readlink("%s/%d/cwd" % (proc, pid))
        for w in words:  # python3 program.py, not a document it opened
            path = os.path.join(cwd, os.fsdecode(w))
            if re.search(r"\.(py|js|pl|rb|sh|jar|asar)$", path) and \
                    os.path.isfile(path):
                s = os.stat(path)
                marks.append((s.st_size, int(s.st_mtime)))
                break
    except OSError:
        return ""
    return hashlib.sha1(repr(marks).encode()).hexdigest()[:10]


class Guide:
    def __init__(self, folder, tree=None, version=version_of):
        self.folder, self.tree, self.version = folder, tree, version
        self.books, self.keys = {}, {}
        self.top = None
        self.pending = None     # (book, view, control, pid) of the last click
        self.broken = False     # no accessibility here: do not try again

    def reader(self):
        if self.tree is None and not self.broken:
            try:
                import qh_tree
                self.tree = qh_tree.Tree()
            except Exception:
                self.broken = True
        return self.tree

    def book(self, pid, app):
        if pid not in self.keys:
            name = re.sub(r"[^\w.-]", "_", app or "")[:60]
            mark = self.version(pid)
            self.keys[pid] = name and mark and "%s-%s" % (name, mark)
        key = self.keys[pid]
        if not key:
            return None
        if key not in self.books:
            self.books[key] = qh_moves.Book(
                os.path.join(self.folder, key + ".json"))
        return self.books[key]

    def read(self, pid):
        """The window now; None when the program does not tell."""
        tree = self.reader()
        self.top = tree.window(pid) if tree else None
        if self.top is None:
            return None
        now = qh_read.read(self.top)[0]
        return now if now.controls else None

    def arrived(self, pid, app, now=None):
        """The window has come to rest: note where the last click led."""
        if self.pending is None:
            return now
        book, at, control, was = self.pending
        self.pending = None
        if was != pid:
            return now  # another program: not a move within this one
        now = now or self.read(pid)
        if now is None or now.unread:
            return now
        book.learn(at, control, book.add(now))
        book.forget()
        book.save()
        return now

    def clicking(self, pid, app, words):
        """Just before a click on a label, one of the alternatives `words`."""
        if self.broken:
            return
        now = self.read(pid)
        self.arrived(pid, app, now)
        self.pending = None
        book = now and not now.unread and self.book(pid, app)
        if not book:
            return
        same = [c for c, n in now.controls.items()
                if n == 1 and c[1] in map(qh_views.plain, words)]
        if len(same) == 1:
            self.pending = book, book.add(now), same[0], pid

    def known(self, pid, app, most=60):
        """The words of what go() can reach from here, nearest first."""
        now = self.read(pid)
        book = now and self.book(pid, app)
        at = book.where(now)[0] if book else None
        if at is None:
            return []
        out, todo, been = [], [at], {at}
        while todo:
            v = todo.pop(0)
            for a, c in book.moves:
                to = book.leads_to(a, c) if a == v else None
                if to is not None and to not in been:
                    been.add(to)
                    todo.append(to)
                    out += [k[1] for k, n in book.views[to].fixed.items()
                            if n == 1 and k[1] and k[1] not in out and
                            k not in book.views[at].fixed]
        return out[:most]

    def walk(self, pid, app, words, press):
        """qh_moves.walk in this program."""
        book = self.book(pid, app)
        if self.reader() is None or book is None:
            return None, None, ["this program does not tell what is in its "
                                "windows"]
        self.pending = None
        empty = qh_views.reading()
        return qh_moves.walk(book, lambda: self.read(pid) or empty, press,
                             words)

    def node(self, control):
        """The one node that is this control in the window read last."""
        import qh_tree
        found = qh_tree.find(self.top, control) if self.top else []
        return found[0] if len(found) == 1 and \
            "sensitive" in found[0].states else None
