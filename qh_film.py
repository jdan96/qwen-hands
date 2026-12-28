#!/usr/bin/env python3
"""Keeps the pictures of a hidden desktop, at most ten a second and none while
nothing changes. qh_hidden.py starts it in there for
QWEN_HANDS_HIDDEN_FILM=FOLDER; a picture is named by its time in seconds."""

import os
import sys
import time

from PIL import Image

import qh_window

HERE = os.path.dirname(os.path.abspath(__file__))
SIDE = 960          # pixels of the picture's longer side
EVERY_S = 0.1


def film(folder):
    sys.path.insert(0, os.path.join(HERE, "capture"))
    import client
    os.umask(0o077)  # pictures of all that is done there: for this user only
    os.makedirs(folder, exist_ok=True)
    sway = qh_window.Ipc(os.environ["SWAYSOCK"])
    camera = client.Capture()
    while True:
        start = time.monotonic()
        screen = sway.ask(sway.OUTPUTS)[0]["rect"]  # it can change
        size = screen["width"], screen["height"]
        w, h, rgb = camera.grab(0, 0, *size)
        picture = Image.frombytes("RGB", (w, h), bytes(rgb))
        picture.thumbnail((SIDE, SIDE))
        picture.save(os.path.join(folder, "%.3f.jpg" % start), quality=85)
        camera.wait(0, 0, *size, 1000)
        time.sleep(max(0, EVERY_S - (time.monotonic() - start)))


if __name__ == "__main__":
    film(sys.argv[1])
