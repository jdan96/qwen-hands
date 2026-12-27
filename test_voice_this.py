"""qh_this: which place a pointing word means. Trails are made by hand."""
import random
import unittest

import qh_this


def said(text, start=0.0, long=0.3):
    out = []
    for w in text.split():
        out.append((w, round(start, 3), round(start + long, 3)))
        start += long + 0.05
    return out


def trail(*stops, rate=500, shake=0.0):
    """stops: (from, until, x, y); between them the pointer travels."""
    rnd, out = random.Random(2), []
    for n, (a, b, x, y) in enumerate(stops):
        if n:
            _, t0, x0, y0 = stops[n - 1]
            steps = max(2, int((a - t0) * rate))
            out += [(t0 + (a - t0) * k / steps, x0 + (x - x0) * k / steps,
                     y0 + (y - y0) * k / steps) for k in range(1, steps)]
        t = a
        while t < b:
            out.append((t, x + rnd.gauss(0, shake), y + rnd.gauss(0, shake)))
            t += 0.004 if shake else 0.05
    return out


def places(points):
    return [(p.word, round(p.x, -1), round(p.y, -1)) for p in points]


class WordTests(unittest.TestCase):
    def points(self, text):
        words = text.split()
        return [words[i] for i in qh_this.pointing(words)]

    def test_three_languages(self):
        self.assertEqual(self.points("Move this file over there."),
                         ["this", "there."])
        self.assertEqual(self.points("Copia esto y pégalo ahí."),
                         ["esto", "ahí."])
        self.assertEqual(self.points("Mueve este archivo allí."),
                         ["este", "allí."])
        self.assertEqual(self.points("Copia isto e cola aí."),
                         ["isto", "aí."])
        self.assertEqual(self.points("Põe este arquivo naquela pasta, lá."),
                         ["este", "naquela", "lá."])

    def test_words_that_only_look_like_it(self):
        for text in ("Write to Marta that I will be late.",
                     "There is a problem", "Show me this week",
                     "La ventana está abierta", "Abre la carpeta",
                     "Llama esta tarde", "Por eso no abre",
                     "A janela está aberta", "Mostra esta semana",
                     "Open Firefox"):
            self.assertEqual(self.points(text), [], text)

    def test_that_with_a_thing_does_point(self):
        self.assertEqual(self.points("open that one"), ["that"])
        self.assertEqual(self.points("click that button"), ["that"])


class PlaceTests(unittest.TestCase):
    def test_this_and_there_are_two_places(self):
        words = said("move this file over there")
        found = qh_this.pointed(words, trail((-.5, .9, 100, 200),
                                             (1.3, 2.5, 900, 700)))
        self.assertEqual(places(found), [("this", 100, 200),
                                         ("there", 900, 700)])

    def test_the_pointer_was_there_before_the_key(self):
        """A mouse that stands still says nothing at all: one point."""
        found = qh_this.pointed(said("please delete this"),
                                [(-0.2, 640, 480)])
        self.assertEqual(places(found), [("this", 640, 480)])

    def test_the_hand_comes_after_the_word(self):
        words = said("move this over there")
        found = qh_this.pointed(words, trail((-.5, .7, 100, 200),
                                             (1.7, 2.4, 900, 700)))
        self.assertEqual(places(found)[1], ("there", 900, 700))

    def test_one_word_and_the_pointer_goes_on(self):
        found = qh_this.pointed(said("delete this"), trail(
            (-.5, .5, 1500, 900), (0.9, 1.6, 300, 300)))
        self.assertEqual(places(found), [("this", 300, 300)])

    def test_this_one_here_is_one_place(self):
        words = said("move this one here to that folder")
        found = qh_this.pointed(words, trail((-.3, 1.3, 100, 200),
                                             (1.7, 3.0, 900, 700)))
        self.assertEqual(places(found), [
            ("this", 100, 200), ("here", 100, 200), ("that", 900, 700)])

    def test_a_correction_of_the_aim_is_not_a_place(self):
        found = qh_this.pointed(said("open that one"), trail(
            (-.6, -.3, 2000, 100), (0.2, 0.3, 480, 500),
            (0.36, 1.5, 520, 500)))
        self.assertEqual(places(found), [("that", 520, 500)])

    def test_a_trembling_hand_rests(self):
        stops = qh_this.rests(trail((0, 1, 400, 400), shake=1.5))
        self.assertEqual(len(stops), 1)
        self.assertAlmostEqual(stops[0].x, 400, delta=6)

    def test_always_moving(self):
        moving = [(t / 100, t * 10, 50) for t in range(200)]
        found = qh_this.pointed(said("look at this"), moving)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0].x, 1000, delta=30)

    def test_no_trail_no_place(self):
        self.assertEqual(qh_this.pointed(said("delete this"), []), [])
        self.assertEqual(qh_this.pointed([], [(0, 1, 1)]), [])
        self.assertEqual(qh_this.pointed(said("open Firefox"),
                                         [(0, 1, 1)]), [])


class LineTests(unittest.TestCase):
    def test_the_line_for_the_ai(self):
        points = qh_this.pointed(said("Move this file over there."), trail(
            (-.5, .9, 100, 200), (1.3, 2.5, 900, 700)))
        self.assertEqual(
            qh_this.told(points, lambda x, y: "a.txt" if x < 500 else ""),
            'While speaking the user pointed: "this" at 100,200 (a.txt), '
            'then "there" at 900,700.')
        self.assertEqual(qh_this.told([]), "")


class PeopleTests(unittest.TestCase):
    def test_better_than_the_middle_of_the_word(self):
        """On simulated people (gym/voice_trails.py), whatever the timing."""
        import os
        import sys
        gym = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gym")
        sys.path.insert(0, gym)
        try:
            import voice_trails
        finally:
            sys.path.remove(gym)
        for name, hand in voice_trails.HANDS.items():
            r, _ = voice_trails.rates(250, *hand)
            self.assertGreater(r["qh_this"], .04 + max(
                r["start"], r["middle"], r["end"]), name)


if __name__ == "__main__":
    unittest.main()
