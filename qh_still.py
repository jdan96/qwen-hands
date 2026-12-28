"""What stands still in a window where something always moves: a game, a film
beside its buttons, a menu before a drifting sky.

The pictures of the last moments are laid over each other. A pixel that kept
its colour in all of them belongs to a label, a button or a panel; the others
get one plain colour, so that the letters before a moving background can be
read like any others.

It only compares pictures. Nothing here clicks or reads.
"""

SAME = 8         # levels: a pixel that changed by no more stood still
LOOKS = 3        # so many pictures at least...
SPAN_S = 0.28    # ...over so long, before anything counts as standing still
AGAIN = 1.6      # the next reading is due when the span has grown this much
ANEW_S = 1.2     # after this long the pictures are collected anew: what came
#                  up meanwhile stands still only since then
BLOCK = 32       # px: the plain colour is chosen for squares of this size


class Moving:
    """The pictures of one wait, laid over each other."""

    def __init__(self):
        self.least = self.most = None  # of each pixel, over all pictures
        self.waiting = []              # pictures not laid over them yet
        self.places, self.began, self.n = None, 0.0, 0
        self.due_s = SPAN_S

    def add(self, now, full, places):
        """One more picture; those before it count as long as the window has
        not moved."""
        if self.places != places or not self.n or \
                now - self.began > ANEW_S and self.due_s > ANEW_S:
            self.__init__()
            self.places, self.began = places, now
        self.n += 1
        self.waiting.append(full)
        if self.least is not None or len(self.waiting) > 5:
            self._lay()

    def due(self, now):
        """Is there enough to read what stands still, and more than at the
        last reading?"""
        return self.n >= LOOKS and now - self.began >= self.due_s

    def _lay(self):
        import numpy as np
        for full in self.waiting:
            if self.least is None:
                self.least, self.most = full.copy(), full.copy()
            else:
                np.minimum(self.least, full, out=self.least)
                np.maximum(self.most, full, out=self.most)
        self.waiting = []

    def picture(self, now, full):
        """(the picture with a plain colour where something moved, bool array:
        what stood still)."""
        import numpy as np
        self.due_s = max(self.due_s, now - self.began) * AGAIN
        self._lay()
        off = self.most - self.least
        still = (off[..., 0] <= SAME) & (off[..., 1] <= SAME) & \
            (off[..., 2] <= SAME)
        out = full.copy()
        for x0, y0, x1, y1 in self.places:
            part = still[y0:y1, x0:x1]
            rows = np.flatnonzero(~part.all(axis=1))
            cols = np.flatnonzero(~part.all(axis=0))
            if len(rows):
                # with a margin: what is around it says which colour suits
                box = np.s_[max(y0, y0 + rows[0] - BLOCK):
                            min(y1, y0 + rows[-1] + 1 + BLOCK),
                            max(x0, x0 + cols[0] - BLOCK):
                            min(x1, x0 + cols[-1] + 1 + BLOCK)]
                out[box] = plain(out[box], still[box])
        return out, still


def plain(rgb, still):
    """The picture with everything that moved in the plain colour that suits
    what stands still around it: that of a panel's rest, that of the outline
    of letters, or else one that lets the letters stand out."""
    import numpy as np
    h, w = still.shape
    inner = still.copy()  # with nothing that moved beside it
    inner[1:] &= still[:-1]
    inner[:-1] &= still[1:]
    inner[:, 1:] &= still[:, :-1]
    inner[:, :-1] &= still[:, 1:]
    rim, solid = still & ~inner, _solid(still, 5)
    rows, cols = -(-h // BLOCK), -(-w // BLOCK)

    def sums(mask):
        """(how many pixels, their sum of colours) in each square and the
        squares around it."""
        out = np.zeros((rows + 2, cols + 2, 4))
        y, x = np.nonzero(mask)
        at = (y // BLOCK + 1) * (cols + 2) + x // BLOCK + 1
        for i in range(4):
            out[..., i] = np.bincount(
                at, rgb[y, x, i] if i < 3 else None,
                (rows + 2) * (cols + 2)).reshape(rows + 2, cols + 2)
        out[1:-1] += out[:-2].copy() + out[2:]
        out[:, 1:-1] += out[:, :-2].copy() + out[:, 2:]
        out = out[1:-1, 1:-1]
        return out[..., 3], out[..., :3] / np.maximum(1, out[..., 3:])

    many, panel = sums(solid)
    n_rim, edge = sums(rim)
    n_in, middle = sums(inner & ~solid)
    light = edge.mean(axis=2)
    outlined = (n_in > 0.1 * n_rim) & (
        np.abs(middle - edge).max(axis=2) >= 40)
    colour = np.where(outlined[..., None], edge,
                      np.where(light > 127, 20, 235)[..., None])
    colour = np.where((many > 0)[..., None], panel, colour)
    colour[(n_rim + n_in + many) == 0] = 128
    y, x = np.nonzero(~still)
    out = rgb.copy()
    out[y, x] = colour[y // BLOCK, x // BLOCK]
    return out


def _solid(still, reach):
    """What stands still in all directions for `reach` pixels: a panel, no
    letter."""
    import numpy as np
    n = 2 * reach + 1
    total = np.zeros((still.shape[0] + n, still.shape[1] + n), np.int32)
    total[reach + 1:-reach, reach + 1:-reach] = still
    total = total.cumsum(axis=0).cumsum(axis=1)
    return total[n:, n:] - total[:-n, n:] - total[n:, :-n] + \
        total[:-n, :-n] >= n * n
