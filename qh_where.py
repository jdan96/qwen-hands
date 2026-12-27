"""Where the user points while they speak. niri and Sway tell nobody where
the pointer is. The watcher of the real mouse knows when it moves, and
qh-capture finds it in the picture ("where"): so each time it comes to rest,
one look says where.

    f = Follow(where, on)    where() -> (x, y) or None
    f.moved()                for each movement; returns at once
    f.close()

on(when, x, y): it came to rest there at that time; on(when, None, None): it
left. That is what qh_this.pointed() wants as a trail."""

import threading
import time

REST_S = 0.08   # so long without a movement is a rest


class Follow:
    def __init__(self, where, on, clock=time.monotonic):
        self.where, self.on, self.clock = where, on, clock
        self.last = clock() - 1.0   # it may have rested there for long
        self.resting = self.over = False
        self.lock, self.news = threading.Lock(), threading.Event()
        self.news.set()
        threading.Thread(target=self._run, daemon=True).start()

    def moved(self):
        with self.lock:
            self.last = self.clock()
            if self.resting:
                self.resting = False
                self.on(self.last, None, None)
        self.news.set()

    def close(self):
        self.over = True
        self.news.set()

    def _run(self):
        try:
            while True:
                self.news.wait()
                while not self.over and self.clock() - self.last < REST_S:
                    time.sleep(REST_S / 4)
                self.news.clear()
                if self.over:
                    return
                at = self.last
                place = self.where()
                with self.lock:
                    if place and self.last == at and not self.over:
                        self.resting = True
                        self.on(at, *place)
        finally:
            close = getattr(self.where, "close", None)
            if close:
                close()


class Eyes:
    """where() by a qh-capture of its own: the server's may be waiting for a
    change on the screen just now. It starts with the first look."""

    def __init__(self, start, size):
        self.start, self.size, self.cap = start, size, None

    def __call__(self):
        if self.cap is None:
            self.cap = self.start()
        try:
            return self.cap and self.cap.where(*self.size)
        except (RuntimeError, OSError):
            return None  # this desktop cannot: "this" has no place then

    def close(self):
        if self.cap:
            self.cap.close()
