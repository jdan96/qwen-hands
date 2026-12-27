"""qh_ears: what it makes of the sound, without a model and a microphone."""
import unittest

import qh_ears

try:
    import numpy as np
except ImportError:
    np = None

RATE = qh_ears.RATE


@unittest.skipUnless(np, "no numpy")
class SoundTests(unittest.TestCase):
    def setUp(self):
        self.said, self.was = [], qh_ears.say
        qh_ears.say = lambda **what: self.said.append(what)
        self.random = np.random.default_rng(1)
        self.t = np.arange(3 * RATE) / RATE

    def tearDown(self):
        qh_ears.say = self.was

    def sound(self, x):
        s = qh_ears.Sound()
        for a in range(0, len(x), 640):
            s.add((x[a:a + 640] * 32767).astype("<i2").tobytes(),
                  100 + (a + 640) / RATE)
        return s

    def talk(self, loud):
        """Syllables of noise, four a second, from 1 s on."""
        return loud * self.random.standard_normal(len(self.t)) * np.maximum(
            0, np.sin(2 * np.pi * 4 * self.t)) * (self.t > 1)

    def test_it_knows_when_the_first_sample_was_made(self):
        s = self.sound(self.talk(0.1))
        self.assertAlmostEqual(s.began, 100, places=3)
        self.assertEqual(self.said, [{"is": "recording", "at": s.began}])
        self.assertEqual(s.n, 3 * RATE)

    def test_a_long_sentence_fits(self):
        s = self.sound(np.tile(self.talk(0.1), 12))
        self.assertEqual(s.n, 36 * RATE)
        self.assertGreater(abs(s.part(35 * RATE, 36 * RATE)).max(), 0.05)

    def test_nobody_speaks(self):
        t, n = self.t, self.random.standard_normal(len(self.t))
        for x in (0 * t, 0.00002 * n, 0.02 * n, 0.05 * np.sin(314 * t),
                  0.3 * np.convolve(n, np.ones(40) / 40, "same")):
            self.assertFalse(self.sound(x).speech())

    def test_somebody_speaks_also_quietly_and_under_a_hum(self):
        hum = 0.05 * np.sin(2 * np.pi * 50 * self.t) + 0.02
        for x in (self.talk(0.1), self.talk(0.003), hum + self.talk(0.01)):
            self.assertTrue(self.sound(x).speech())

    def test_quiet_is_what_follows_the_words(self):
        x = np.concatenate([self.talk(0.1), np.zeros(RATE)])
        s = self.sound(x + 0.0003 * self.random.standard_normal(len(x)))
        self.assertTrue(s.quiet(int(3.1 * RATE), s.n))
        self.assertFalse(s.quiet(2 * RATE, 3 * RATE))
        noisy = self.sound(x + 0.05 * self.random.standard_normal(len(x)))
        self.assertFalse(noisy.quiet(int(3.1 * RATE), noisy.n))


class SameTests(unittest.TestCase):
    def test_what_two_readings_share_ends_at_a_word(self):
        for a, b, same in (
                ("Open Fire", "Open Firefox and", "Open "),
                ("Open Firefox", "Open Firefox", "Open Firefox"),
                ("Open Firefox and look", "Open Firefox and",
                 "Open Firefox and "),
                ("Click", "Certainly", ""), ("", "Open", "")):
            self.assertEqual(a[:qh_ears.same(a, b)], same, (a, b))


if __name__ == "__main__":
    unittest.main()
