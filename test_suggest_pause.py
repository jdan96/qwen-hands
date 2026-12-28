"""The user takes the mouse while the hands fill in fields that open lists: at
any picture they take and before any press. The form is the one of
test_suggest.py, on a clock of its own."""

import unittest

import numpy as np

import qh_suggest
import qwen_hands
from test_suggest import Form, Hands

WANT = {"From": "Madrid", "To": "Lisbon", "Passenger": "Ana Costa"}


class User:
    """What qh_suggest asks a qh_pause.Pauser."""
    count, paused, lost = 0, False, 0.0

    def unchanged(self, count):
        if self.paused or self.count != count:
            raise qwen_hands.Paused("the user took the mouse")


class Interrupted(Hands):
    """At the `at`th picture or press the user brings a window of their own in
    front. They are done when the step is begun again."""
    Paused = qwen_hands.Paused

    def __init__(self, form, at):
        super().__init__(form)
        self.at, self.n, self.redo = at, 0, False
        self.user = self.ctx["pauser"] = User()
        for name in ("click", "key", "escape", "select_all"):
            setattr(form, name, self.gated(getattr(form, name)))

    def event(self):
        self.n += 1
        if self.n == self.at:
            self.user.paused = True
            self.user.count += 1

    def gated(self, press):
        def run(*args):
            self.event()
            if self.user.paused:
                self.ctx["_out"] -= 1  # it does not go out
                raise self.Paused("the user has the mouse")
            press(*args)
        return run

    def grab(self, rect=None):
        self.event()
        a, scale = super().grab(rect)
        return (np.full_like(a, 90) if self.user.paused else a), scale

    def tool_type_text(self, args, ctx):
        entered, n = qh_suggest.valid(self, ctx), 0
        try:
            for c in args["text"]:
                ctx["_out"] += 1
                self.form.key(c)
                n += 1
        finally:
            if entered:
                qh_suggest.typed(self, ctx, args["text"][:n])
        return {}

    def fill(self, name, text):
        """In the order of qwen_hands.enter_field()."""
        if self.redo:
            qh_suggest.unhide(self, self.ctx, self)
        was = self.grab()[0] if self.entered is None or self.redo \
            else self.entered.was
        failure = self.click(self.form.place[name], True)
        if failure:
            return failure
        qh_suggest.enter(self, self.ctx, self.form.place[name], was, 1.0,
                         name)
        try:
            self.select_all(self.ctx)
        finally:
            self.entered.count = self.ctx["_out"]
        self.tool_type_text({"text": text}, self.ctx)

    def step(self, do):
        """As qh_pause.Pauser.run()."""
        while True:
            memory = {k: v for k, v in vars(self).items() if k not in (
                "entered", "careful", "n", "redo")}
            try:
                failure = do()
                if not (failure and self.user.paused):
                    return failure
            except self.Paused:
                pass
            finally:
                self.user.paused = False
            vars(self).update(memory)
            self.redo = True
            self.form.wait(2.0)


def plan(at, toolkit, layout, delay):
    """(what went wrong, the form, the number of pictures and presses)."""
    form = Form(toolkit, layout, delay / 1000.0)
    hands = Interrupted(form, at)
    failure = None
    for name, text in WANT.items():
        failure = failure or hands.step(lambda: hands.fill(name, text))
    failure = failure or hands.step(lambda: hands.click(form.button, False))
    form.wait(1.0)
    return failure, form, hands.n


class AnyMomentTests(unittest.TestCase):
    def every_moment(self, *how, but=()):
        at = count = 0
        while at <= count:
            failure, form, n = plan(at, *how)
            count = count or n
            if at not in but:
                with self.subTest(how=how, at=at):
                    self.assertIsNone(failure)
                    self.assertEqual((form.text, form.pressed), (WANT, 1))
            at += 1
        self.assertGreater(count, 30)

    def test_a_list_that_comes_with_the_text(self):
        self.every_moment("qt", "below", 0)

    def test_a_list_that_takes_the_click(self):
        """Both fields are written again, and the user comes in between. (A
        list that had opened 6 ms before the click on the next field: a pause
        in the next 12 ms hides that it was a row of it that got the click.)"""
        self.every_moment("qt", "below", 50, but=(12, 13))

    def test_a_list_that_stays_open(self):
        self.every_moment("gtk4", "beside", 100)

    def test_a_list_that_comes_while_they_have_the_mouse(self):
        self.every_moment("web", "below", 200)


if __name__ == "__main__":
    unittest.main()
