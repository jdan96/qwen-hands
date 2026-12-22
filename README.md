<div align="center">

# qwen-hands

**Give any AI model a mouse and a keyboard on your real Linux or Mac desktop.**

A computer-use MCP server: it sees your screen, clicks, types, drags and opens apps. You take over by moving the mouse.

![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)
![Linux](https://img.shields.io/badge/Linux-niri%20%7C%20KDE%20Plasma%20%7C%20Sway-ffbc00)
![macOS](https://img.shields.io/badge/macOS-14%2B-999999?logo=apple&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-6b4fbb)

<img src="docs/mines-20s.gif" width="480" alt="An AI wins a game of Minesweeper in 20 seconds through qwen-hands, shown in real time">

<sub>Claude Haiku 5.5 wins Minesweeper in 20 seconds. Real time, made from the pictures the AI took while playing. The rings are its clicks; the clock and the end card are added.</sub>

</div>

## Why you might like it

- **Works with the model you already use.** Claude Code, Qwen Code, Codex or any other MCP client, with a cloud model or one on your own GPU. It has to read pictures and call tools.
- **Your real desktop.** Your apps, windows and browser, on Wayland or macOS. No virtual machine and no browser plugin.
- **Fast.** A look at the screen takes about 50 ms on my PC. One call can carry many clicks, so the model spends fewer turns.
- **You stay in charge.** Move the mouse or press Esc twice and it stops at once.

## Quick start

On CachyOS, Arch and other systems with pacman, or on a [Mac](#macos):

```bash
git clone https://github.com/jdan96/qwen-hands
cd qwen-hands && ./install.sh
```

On Linux the installer shows what it will change and asks first. On a Mac it only writes inside this folder. Then connect your AI app, from the same folder:

```bash
# Claude Code
claude mcp add --scope user qwen-hands -- python3 "$PWD/qwen_hands.py"

# Qwen Code
qwen mcp add --scope user qwen-hands python3 "$PWD/qwen_hands.py"

# Codex
codex mcp add qwen-hands -- python3 "$PWD/qwen_hands.py"
```

On a Mac, use `"$PWD/.venv/bin/python"` in place of `python3`, and give your terminal the [permissions](#macos) it needs. On Linux, log out and back in if the installer says so. Then open your AI app and ask:

> Use qwen-hands to list my open windows.

If that works, give it something to do:

> Open a text editor and write a haiku about my desktop.

Your AI app may ask before it uses a tool. Answer with the keyboard: if you move the mouse, qwen-hands thinks you are taking over.

Something not working? `./install.sh --check` tells you what is missing and how to fix it.

## You stay in charge

> [!IMPORTANT]
> **Move the mouse or press Esc twice** and it stops. While an action is running, any key, click or scroll of yours stops it too. It stays stopped until you press **Enter** in the AI app, at least 3 seconds after its last refused try.

Your own mouse and keyboard keep working the whole time. A popup shows while the AI has control, with its last key or click, and says when you stopped it. It does not show while the AI only looks at the screen.

Treat it like handing someone your keyboard: the model can reach whatever you can, and a web page can contain text that tries to trick it. With a cloud model, the pictures of your screen leave your computer. Close what you don't want it to see, and stay near for anything you couldn't undo.

## What it can do

| Tool | What it does |
|---|---|
| `look` | Takes a picture of the screen or the focused window, or zooms into a region |
| `click` / `move` / `drag` / `scroll` | Uses the mouse. One `click` call can click many places |
| `type_text` / `press` | Types text or presses keys like `ctrl+l` |
| `open_app` / `windows` / `focus` | Starts apps, lists windows and switches between them |
| `elements` | Finds buttons and fields by name and numbers them on the picture |
| `run_actions` | Does several actions in one call and returns one picture at the end |
| `run_code` | Runs a short Python program the model wrote, in a sandbox without network or access to your home folder. Good ones can be saved and reused |
| `replay` | Saves the steps of a task that worked and does them again in one call, without the model thinking. It checks every place before it clicks and stops if the screen looks different |
| `set_speed` | From `instant` to `slow`, which glides so you can follow it |

Every action can return a fresh picture in the same call, so the model doesn't have to ask for one.

## Desktops

| Desktop | State |
|---|---|
| niri | Works. I use it every day |
| KDE Plasma 6 | New. Pictures, windows and the popup work in a test session; mouse and typing haven't been tried on a real one yet. Run `python3 check.py --mouse` first: it moves the pointer to three spots, says whether it landed right, and tests the stop. [Tell me how it goes](https://github.com/jdan96/qwen-hands/issues) |
| Sway | Pictures, windows and elements work in a test session |
| Hyprland, X11 | Written, not tried on a real one yet |
| macOS 14 or later | New. Opening apps, typing, clicking, dragging, scrolling and `run_code` work on an Apple silicon Mac with macOS 27, the only one tried. A second display and other Spaces haven't been tried |

It works with one screen: the one at the top left of your layout, or the main display on a Mac. On KDE it can only type characters that are on your keyboard layout, so no emoji there.

## macOS

You need Python 3 and Apple's command line tools (`xcode-select --install`). `./install.sh` writes only inside this folder.

macOS gives permissions to the app the server runs in, so to your terminal, and every program in that app gets them too. If your AI app is a desktop app and not a terminal program, they go to that app. In System Settings > Privacy & Security, allow it, then quit it completely and open it again:

| Permission | Without it |
|---|---|
| Accessibility (on macOS 27 maybe "Device Control and Data Access") | No mouse, keyboard, `focus` or `elements` |
| Input Monitoring | It can't see you take over, so it refuses to act |
| Screen & System Audio Recording | No pictures and no window titles |

`.venv/bin/python check.py --ask` lets macOS ask for them.

<details>
<summary><b>What is different on a Mac</b></summary>

- `super` is Command and `alt` is Option, so copy is `super+c`. `open_app` takes an app's name, such as `Safari`.
- Coordinates are points; zoomed pictures use all the pixels of a Retina display.
- A menu bar icon shows that the screen is recorded, until 30 s after the last picture.
- While a password field has the focus, or your terminal's Secure Keyboard Entry is on, macOS hides the keyboard from the stop watcher. Moving the mouse still stops the AI, but Esc doesn't, and Enter can't allow it again.
- `run_code` uses Apple's `sandbox-exec`, and the program can't start other programs.
- [docs/mac-live-test.md](docs/mac-live-test.md) is a five-minute test of the rest.

</details>

## How it works

<p align="center"><img src="docs/how-it-works.svg" width="820" alt="Your model calls qwen_hands.py over MCP. It takes screenshots to see, uses a virtual mouse and keyboard to act, and asks the desktop for its windows and buttons. Moving the mouse or pressing Esc twice stops it."></p>

I built it to let [Qwen](https://github.com/QwenLM/qwen-code), running on my own GPU, use my real desktop. That's where the name comes from.

Most of the time in a task is the model thinking between steps, so the tools are built to save steps: many clicks in one call, a picture back with every action, and small programs for repeated work.

## More

<details>
<summary><b>Other distros, or installing by hand</b></summary>

Install your distro's versions of these, then run `SKIP_PACKAGES=1 ./install.sh`:

- `python-evdev`, `Pillow`, `numpy`, `libxkbcommon`, `gcc`, `pkgconf`
- niri, Sway, Hyprland: `grim`, `wtype`, `wl-clipboard` and the Wayland development files
- KDE Plasma: the libsystemd development files, and `spectacle` as a fallback
- X11: `xdotool`
- `bubblewrap` for `run_code`
- `qml6` and `layer-shell-qt` for the popup
- `python-gobject` and `at-spi2-core` for `elements`

The script also gives you access to `/dev/uinput` (the virtual mouse) and adds you to the `input` group, so qwen-hands can notice when you take over. Any program you run can then read your keyboard and mouse directly.

For AI apps that take JSON settings:

```json
{
  "mcpServers": {
    "qwen-hands": {
      "command": "python3",
      "args": ["/full/path/to/qwen_hands.py"]
    }
  }
}
```

</details>

<details>
<summary><b>When something is wrong</b></summary>

- **"The stop watcher is not running":** log out and back in. The `input` group only counts from your next login. On a Mac: allow your terminal under Input Monitoring, then quit it and open it again.
- **Every call says you took over:** you stopped it earlier, maybe without meaning to: moving the mouse to click "Allow" in your AI app counts. Wait three seconds, press Enter in the AI app and ask again.
- **The model says it got no picture:** the model and the app both have to handle pictures. A local model needs its vision part (the `mmproj` file in llama.cpp).
- **KDE doesn't give pictures or windows:** run `./install.sh` again, then log out and in.
- **You moved the folder:** run `./install.sh` again and connect your AI app again.
- **Your clipboard changed on niri:** niri can only hand over a picture of a tiled window through the clipboard. qwen-hands puts back what was there (files, a picture or text), but a clipboard manager will also list that picture.
- **No popup:** it needs `layer-shell-qt`, and a desktop that supports it. GNOME and X11 don't.

</details>

<details>
<summary><b>Settings</b></summary>

Environment variables for the server:

| Variable | What it does |
|---|---|
| `QWEN_HANDS_SPEED` | `instant`, `fast` (default), `normal` or `slow` |
| `QWEN_HANDS_MAX_SIDE` | Longest side of a picture in pixels, 1280 by default |
| `QWEN_HANDS_CUE_IDLE` | Seconds the popup stays after the last action, 30 by default |
| `QWEN_HANDS_NO_CUE=1` | No popup |
| `QWEN_HANDS_TIMING` | Path of a file that gets one line per call: how long it took and on what |
| `QWEN_HANDS_FAKE` | Path of a log file. Nothing real happens; every action is written there |

</details>

<details>
<summary><b>Development</b></summary>

```bash
python3 runtests.py # all tests, about 30 seconds
python3 bench.py    # how long each tool takes
```

The tests never touch your mouse. To add a desktop, add one class to `qh_desktop.py`. `gym/` starts a hidden Sway session where a model can practise while you keep using your computer; it isn't connected to the server yet.

</details>

<details>
<summary><b>Updating and removing it</b></summary>

To update: `git pull && ./install.sh`.

To remove it on Linux:

```bash
claude mcp remove --scope user qwen-hands
./install.sh --remove
rm -rf ~/.config/qwen-hands ~/.local/share/qwen-hands
```

On a Mac: remove it from your AI app, delete this folder, and switch the three permissions off again if nothing else in your terminal needs them.

</details>

## License

MIT
