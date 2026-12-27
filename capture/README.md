# qh-capture

Persistent screen-capture helper for qwen-hands on niri (Wayland). It replaces
one `grim` process per screenshot and the "poll grim checksums until the screen
stops changing" loop. Capture only: it never sends input events.

(On a Mac the helper is `qh-mac`: the same protocol plus windows, focus, input
and the stop watcher, listed at the top of `qh-mac.swift`.)

Build: `./build.sh` (gcc, wayland-scanner, wayland-client). The protocol XML is
in `proto/` (wlr-screencopy-unstable-v1, from wlroots/wlr-protocols).

## Protocol (stdin → stdout, one reply per line, flushed)

| command | reply |
|---|---|
| `grab X Y W H` | `ok W H\n` + W·H·3 bytes RGB, or `err MSG\n` |
| `wait X Y W H TIMEOUT_MS` | `changed\n`, `timeout\n` or `err MSG\n` |

- The first `wl_output` is used. Coordinates are output-local logical pixels
  (scale 1 here, so the same as physical pixels).
- A rect that sticks out of the output is clipped by niri; `ok W H` gives the
  real size. A rect fully outside → `err capture failed`.
- The shm buffer is reused while the size stays the same.
- Exits when stdin closes.

Python: `client.py` → `Capture().grab(x, y, w, h) -> (w, h, rgb)` and
`Capture().wait(x, y, w, h, timeout_ms) -> bool`. It starts the helper once,
restarts it if it died, and raises `CaptureError` on `err` replies.
Tests: `python3 -m unittest capture/test_client.py` (skips without
`WAYLAND_DISPLAY`).

## How `wait` works (damage semantics measured on niri 26.04)

- niri keeps one damage tracker per `zwlr_screencopy_manager_v1` object, sized
  to the captured region. qh-capture binds two managers: one for `grab`, one
  for `wait`, so grabs never disturb waits.
- The first `copy_with_damage` on a fresh tracker (or after the region size
  or position changes) always fires with full damage. It is not instant: it
  fires at niri's next redraw of the output (52–126 ms in tests).
- A plain `copy` through the same manager also updates that tracker. So `wait`
  primes with one plain copy (cost: about 1.3 ms for 90×40, 3.5 ms for
  576×576, 9 ms for full screen, medians). Damage is then relative to "the
  moment the command started".
- Damage outside the region never wakes the wait (niri clips it).
- Damage inside the region without a visible pixel change happens a lot.
  Example: the Noctalia bar repaints its CPU widget about once a second, and
  that damage also covers 14 px of the empty bar to its left. `wait` compares
  the new frame with the primed copy and re-arms when they are identical. So
  `changed` means real pixels changed.
- Copies with damage are only answered at output redraws, so the wake-up comes
  with the frame that shows the change.

## Numbers (live desktop, 2560×1440 @ DP-5, NVIDIA)

`grab` timed end to end through `client.py`; grim is
`grim -t ppm -g "X,Y WxH" -`. Median of 20, interleaved runs:

| rect | qh-capture | grim |
|---|---|---|
| full screen, quiet desktop | 13–14 ms (copy ~5.5 ms) | 38–40 ms |
| 576×576, quiet desktop | 2.4–2.9 ms (copy ~1.6–2 ms) | 15–20 ms |
| full screen, busy GPU (earlier run) | 104 ms | 162 ms |
| 576×576, busy GPU (earlier run) | 1.2 ms | 85 ms |

Full-screen copy time inside niri varies a lot with GPU load (5–90 ms). For
small regions it stays around 1–2 ms.

`wait` latency, using `notify-send` (popup at about 2180..2536, 42..138):
- `changed` arrived a median of +6 ms (range −4 to +29 ms, 8 trials) after a
  second helper polling `grab` every 3 ms first saw the new pixels.
- From starting `notify-send` to `changed`: median 103 ms, which is mostly
  notify-send, D-Bus and the shell drawing the popup.
- With nothing changing, `wait` returns `timeout` at the deadline
  (1000.4–1001.6 ms for 1000) and uses no CPU while it waits (blocked in
  poll).

## Caveats

- Something that changes between your action and the start of `wait` is part
  of the primed reference and is NOT reported. Call `wait` right after the
  action. If the action may have already drawn, compare against a `grab`
  taken before the action.
- While a `wait` is pending and for 10 s afterwards, `niri msg casts` lists a
  `wlr-screencopy` cast for this PID. No bar indicator appeared.
- A region `grab` can differ by up to 4/255 per channel from a crop of a
  full-screen grab where blur or translucency is involved. grim crops a full
  capture, so grim matches the full-screen grab exactly. Full-screen grabs
  matched grim pixel for pixel.
- niri only accepts XRGB8888 shm buffers at offset 0 of a pool of exactly
  their size. Other formats and Y_INVERT are handled in code but were not
  exercised on niri.
- `QH_CAPTURE_STRIP_KB=N` splits big grabs into strips requested together.
  On this machine it was slower (median 31 ms in one piece vs 39–54 ms in
  strips), so it is off by default.
- Debug env: `QH_CAPTURE_DEBUG=1` (timings and damage rects on stderr).
  `QH_CAPTURE_NOPRIME=1` and `QH_CAPTURE_NOCMP=1` turn off priming and the
  pixel compare; they are only for experiments.
- Multi-output setups are not handled (first output only).

## qh-kwin (KDE Plasma 6)

The same `grab` and `wait` commands through KWin's ScreenShot2 service, plus
`script PATH`, which runs a KWin script and returns what it sends back
(`data N\n` + N bytes); qh_desktop.py uses it for windows, focus and screens.
`pointer X Y W H` answers `shown\n` or `hidden\n`: a program can hide the
pointer over its own window, and KWin does not say so.
KWin has no damage events here, so `wait` compares pictures every 30 ms.
Build: `./build.sh kwin` (gcc, libsystemd). `install.sh` writes the .desktop
file that lets it take pictures.
