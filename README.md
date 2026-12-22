<div align="center">

# qwen-hands

Give a local model a mouse and a keyboard.

An MCP server for Linux. It lets an AI see your screen, click, type and drag on your real desktop. Built for [niri](https://github.com/YaLTeR/niri) and KDE Plasma, with early support for Sway, Hyprland, X11 and [macOS](#macos).

![Python 3](https://img.shields.io/badge/python-3-3776AB?logo=python&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-niri%20%7C%20KDE%20%7C%20Sway%20%7C%20Hyprland%20%7C%20X11-ffbc00)
![MCP](https://img.shields.io/badge/MCP-stdio-6b4fbb)
![Tests](https://img.shields.io/badge/tests-250%20passing-2ea44f)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

<img src="docs/minesweeper.gif" width="440" alt="An AI wins a game of Minesweeper by clicking through qwen-hands, shown at double speed">

<sub>An AI winning Mines (8×8) through qwen-hands. The game in the clip took 43 seconds and plays at 2×. Best time since then: 20 seconds, with Claude Haiku 5.5.</sub>

</div>

---

## Why

Most "computer use" tools are tied to one cloud model, one OS, or a browser. I wanted the model running on my own GPU ([Qwen](https://github.com/QwenLM/qwen-code) on llama.cpp) to drive my real desktop: open an app, look at it, click the right thing, and stop the moment I touch the mouse.

It speaks plain MCP over stdin/stdout, so any MCP client can use it. Qwen Code is just the one I use.

## How it works

<p align="center"><img src="docs/how-it-works.svg" width="820" alt="The model calls qwen_hands.py over MCP; it takes screenshots to see, uses a virtual mouse and keyboard to click and type, asks the desktop for its windows and AT-SPI for buttons. Touching the mouse or pressing Esc twice stops it."></p>

All coordinates are pixels of the last picture the model saw. If it zoomed into a region, (0,0) is that region's corner. The server maps them back to the screen, so the model never needs to know the real resolution.

## Tools

| Tool | What it does |
|---|---|
| `look` | Screenshot of the screen, or zoom into a region |
| `windows` / `focus` | List windows; bring one to the front by id |
| `open_app` | Start a program, detached |
| `move` / `click` / `drag` / `scroll` | Pointer actions. `click` takes a list of points, so one call can make many clicks |
| `type_text` / `press` | Type text (accents and newlines work; emoji too, except on KDE) or press keys like `ctrl+l` or `super+o` |
| `elements` | Buttons and fields from the accessibility tree, with numbered marks drawn on the picture |
| `run_actions` | Several actions in one call, one picture at the end |
| `run_code` | Runs a short Python program from the model in a sandbox (`bwrap`), with the same mouse and keyboard tools. Useful programs can be saved and reused |
| `set_speed` | `instant`, `fast`, `normal` or `slow`. Slow shows a smooth glide, nice to watch |

Acting tools take `look_after`, which returns a fresh picture in the same call instead of needing a second `look`. Set it to `"small"` for a small picture or `"changed"` for only the part of the screen that changed.

## You stay in charge

> [!IMPORTANT]
> **Move the mouse or press Esc twice** and qwen-hands stops at once. Pressing a key, clicking or scrolling while an action is running stops it too. After a stop, every action is refused until you press **Enter**, at least 3 seconds after the last refused one.

The pointer is its own virtual device, so your real mouse and keyboard keep working the whole time. A held button is always released, even if something crashes.

An on-screen popup shows while the AI has the mouse, with the last key or click. On niri with [Noctalia](https://github.com/noctalia-dev/noctalia-shell) it uses my plugin; on other Wayland desktops with `layer-shell-qt` (part of KDE Plasma) it comes built in. `QWEN_HANDS_NO_CUE=1` turns it off.

## Desktops

| Desktop | State |
|---|---|
| niri | Works. I use it every day |
| KDE Plasma 6 (Wayland) | New. Pictures, windows, focus, keyboard layouts and the popup work in a hidden test session. The mouse and typing haven't been tried on a real one yet, so [reports](https://github.com/jdan96/qwen-hands/issues) are welcome |
| Sway | Pictures, windows and elements work in a hidden test session |
| Hyprland, X11 | Written, but only tested against recorded command output |
| GNOME | Pictures only, because it can't list windows |
| macOS | New, see [below](#macos). Pictures and windows work; mouse, typing and the stop have only been tested without a real desktop |

qwen-hands picks the right one by itself. `qh_desktop.py` holds everything that differs between them, so adding a desktop means adding one class there.

## Setup

On CachyOS, Arch and similar:

```bash
git clone https://github.com/jdan96/qwen-hands
cd qwen-hands
./install.sh
```

It lists what it will change and asks first. `./install.sh --check` tells you what works, and `python3 check.py --mouse` also tests the pointer. On other distros, or to do it by hand, you need:

- `python-evdev` and `Pillow` (the distro packages are fine)
- for your desktop:
  - niri, Sway, Hyprland: `grim` and `wtype`
  - KDE Plasma: the helper from `capture/build.sh kwin`, plus the `.desktop` file `install.sh` writes so KDE lets it take pictures
  - X11: `xdotool`
- `bubblewrap` for `run_code`, and `numpy`
- optional, for faster pictures on niri, Sway and Hyprland: `capture/build.sh wlr`
- write access to `/dev/uinput` (for example a udev rule for your user's group), and read access to `/dev/input` (the `input` group) so it can see you take over; without that it refuses to act
- for `elements`: AT-SPI (`python-gobject`, `at-spi2-core`) with toolkit accessibility turned on

Then register it with your client. For Claude Code: `claude mcp add qwen-hands -- python3 /path/to/qwen_hands.py`. For Qwen Code, in `~/.qwen/settings.json`:

```json
{
  "mcpServers": {
    "qwen-hands": {
      "command": "python3",
      "args": ["/path/to/qwen_hands.py"],
      "trust": true
    }
  }
}
```

<details>
<summary><b>Trying it without touching your desktop</b></summary>

Set `QWEN_HANDS_FAKE` to a log file. Nothing real happens: every click, key and screenshot is written to that file, and `look` returns a test picture. The test suite uses this mode.

```bash
python3 -m unittest test_qwen_hands
```

</details>

## macOS

Needs macOS 14 or later, Python 3 and Apple's command line tools (`xcode-select --install`). `./install.sh` writes only inside this folder: a Python environment and the Swift helper `capture/qh-mac`. Then:

```bash
claude mcp add --scope user qwen-hands -- "$PWD/.venv/bin/python" "$PWD/qwen_hands.py"
```

macOS gives permissions to the app the server runs in, so to your terminal (or to Claude, if you use the desktop app), and every program in that app gets them too. In System Settings > Privacy & Security, allow it and restart it:

| Permission | Without it |
|---|---|
| Accessibility | no mouse, keyboard, `focus` or `elements` |
| Input Monitoring | qwen-hands can't see you take over, so it refuses to act |
| Screen & System Audio Recording | no pictures and no window titles |

`.venv/bin/python check.py` says what is missing, `--ask` lets macOS ask for it, and `--mouse` tests the pointer and the stop. [docs/mac-live-test.md](docs/mac-live-test.md) is a five-minute test of the rest.

What is different on a Mac:

- `super` is Command and `alt` is Option, so copy is `super+c`. `open_app` takes an app's name, e.g. `Safari`.
- Coordinates are points; zoomed pictures use all the pixels of a Retina display.
- A menu bar icon shows that the screen is recorded, until 30 s after the last picture.
- While a password field has the focus (or your terminal's Secure Keyboard Entry is on), macOS hides the keyboard from the stop watcher: moving the mouse still stops the AI, but Esc doesn't, and Enter can't allow it again.
- `run_code` uses Apple's `sandbox-exec` in place of `bwrap`, and the program can't start other programs.
- A `look` takes about 12 ms (MacBook, 1512×982 points), 0.4 s for the first one.

## Tips for the model

What worked best when playing Mines:

1. Focus the window by id first. A stray keypress can end up in the wrong app.
2. Zoom into the part that matters (`look` with a region). Small cells read much better.
3. Put all the safe clicks into one `click` call at `instant` speed.

## Speed

Pictures go out as JPEG, which takes about 2 ms to encode, against 17 ms for PNG, and is 2.5 times smaller. A real `look` takes about 50 ms on my PC (niri, 2560×1440). `python3 bench.py` measures each tool (p50/p95), so every speed change comes with before and after numbers.

On a typical run most of the time goes to the model thinking between steps, not to the tool. So the tools save model turns: `run_actions` sends several actions at once, every action waits only until the screen settles, and `run_code` lets the model write a loop.

## run_code

The model writes a short Python program that looks, decides and clicks in a loop, instead of one tool call per click. It runs in a bubblewrap sandbox (`qh_sandbox.py`): no network, no home folder, no input devices and no Wayland socket. The program's only way out is a socket back to the server, which checks the stop flag before every call. A run takes about 0.12 s to start. The tests in `test_qh_sandbox.py` try to break out.

## A practice desktop

`gym/` starts a headless Sway session that nobody sees, so a model can practise for hours while you keep using your computer. `gym/wlr-pointer` is a small C helper for a virtual pointer that exists only inside that session (24 ms per click). Your real mouse is never touched. Build it with `gym/build.sh`. It isn't wired into the server yet.

## Limits

- One screen: the one at the top left of your layout (on a Mac: the main display, with the menu bar).
- On KDE, characters that aren't on your keyboard layout, such as emoji, can't be typed.

## License

MIT
