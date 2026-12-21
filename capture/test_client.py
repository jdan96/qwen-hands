"""Live tests for capture/client.py; they only read the screen.
Run: python3 -m unittest capture/test_client.py (needs a Wayland session)."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from client import HELPER, Capture, CaptureError  # noqa: E402


@unittest.skipUnless(os.environ.get("WAYLAND_DISPLAY"), "needs WAYLAND_DISPLAY")
@unittest.skipUnless(os.access(HELPER, os.X_OK), "qh-capture not built (capture/build.sh)")
class CaptureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cap = Capture()

    @classmethod
    def tearDownClass(cls):
        cls.cap.close()

    def test_grab_region(self):
        w, h, rgb = self.cap.grab(10, 20, 64, 48)
        self.assertEqual((w, h), (64, 48))
        self.assertEqual(len(rgb), 64 * 48 * 3)

    def test_grab_reuses_and_resizes(self):
        for size in (16, 16, 33, 16):
            w, h, rgb = self.cap.grab(0, 0, size, size)
            self.assertEqual(len(rgb), size * size * 3)

    def test_grab_clipped_at_output_edge(self):
        _, _, _ = self.cap.grab(0, 0, 1, 1)
        w, h, rgb = self.cap.grab(0, 0, 100000, 100000)  # whole output
        cw, ch, crgb = self.cap.grab(w - 10, h - 5, 100, 100)
        self.assertEqual((cw, ch), (10, 5))
        self.assertEqual(len(crgb), 10 * 5 * 3)

    def test_bad_rect_raises(self):
        with self.assertRaises(CaptureError):
            self.cap.grab(0, 0, 0, 10)
        with self.assertRaises(CaptureError):
            self.cap.grab(100000, 100000, 10, 10)
        # the helper is still usable afterwards
        self.assertEqual(self.cap.grab(0, 0, 2, 2)[:2], (2, 2))

    def test_wait_zero_timeout(self):
        self.assertIs(self.cap.wait(0, 0, 8, 8, 0), False)

    def test_wait_respects_timeout(self):
        t = time.monotonic()
        res = self.cap.wait(0, 0, 8, 8, 300)
        dt = time.monotonic() - t
        self.assertIsInstance(res, bool)
        self.assertLess(dt, 1.0)
        if not res:
            self.assertGreaterEqual(dt, 0.29)

    def test_restarts_after_helper_dies(self):
        self.cap.grab(0, 0, 4, 4)
        self.cap._proc.kill()
        self.cap._proc.wait()
        self.assertEqual(self.cap.grab(0, 0, 4, 4)[:2], (4, 4))


if __name__ == "__main__":
    unittest.main()
