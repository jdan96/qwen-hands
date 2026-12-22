<div align="center">

# qwen-hands

**Give any AI model a mouse and a keyboard on your real Linux desktop.**

It sees your screen, clicks, types, drags and opens apps. You take over by moving the mouse.

![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)
![Linux](https://img.shields.io/badge/Linux-niri%20%7C%20KDE%20Plasma%20%7C%20Sway-ffbc00)
![MCP](https://img.shields.io/badge/MCP-server-6b4fbb)
![Tests](https://img.shields.io/badge/tests-250%20passing-2ea44f)

<img src="docs/mines-20s.gif" width="480" alt="An AI wins a game of Minesweeper in 20 seconds through qwen-hands, shown in real time">

<sub>Claude Haiku 5.5 wins Minesweeper in 20 seconds. Real time, made from the pictures the AI took while playing. The rings are its clicks.</sub>

</div>

## Why you might like it

- **Works with the model you already use.** Claude Code, Qwen Code, Codex or any other MCP client, with a cloud model or one on your own GPU. It only has to read pictures.
- **Your real desktop.** Your apps, windows and browser, on Wayland. No virtual machine and no browser plugin.
- **Fast.** A look at the screen takes about 50 ms on my PC. One call can carry many clicks, so the model spends fewer turns.
- **You stay in charge.** Move the mouse or press Esc twice and it stops at once.

## Quick start

On CachyOS, Arch and other systems with pacman:

```bash
git clone https://github.com/jdan96/qwen-hands
cd qwen-hands && ./install.sh
```

The installer shows what it will change and asks first. Then connect your AI app, from the same folder:

```bash
# Claude Code
claude mcp add --scope user qwen-hands -- python3 "$PWD/qwen_hands.py"

# Qwen Code
qwen mcp add qwen-hands python3 "$PWD/qwen_hands.py"

# Codex
codex mcp add qwen-hands -- python3 "$PWD/qwen_hands.py"
```

Log out and back in, open your AI app and ask:

> Open a text editor and write a haiku about my desktop.

Something not working? `./install.sh --check` tells you what is missing and how to fix it.

## You stay in charge

> [!IMPORTANT]
> **Move the mouse or press Esc twice** and it stops. While an action is running, any key, click or scroll of yours stops it too. It stays stopped until you press **Enter**, at least 3 seconds after its last refused try.

The AI gets its own virtual mouse, so yours keeps working the whole time. A popup shows while it has control, with the last key or click.

Treat it like handing someone your keyboard: the model can reach whatever you can, and a web page can contain text that tries to trick it. With a cloud model, the pictures of your screen leave your computer. Close what you don't want it to see, and stay near for anything you couldn't undo.

## What it can do

| Tool | What it does |
|---|---|
| `look` | Takes a picture of the screen or a window, or zooms into a region |
| `click` / `move` / `drag` / `scroll` | Uses the mouse. One `click` call can click many places |
| `type_text` / `press` | Types text or presses keys like `ctrl+l` |
| `open_app` / `windows` / `focus` | Starts apps, lists windows and switches between them |
| `elements` | Finds buttons and fields by name and numbers them on the picture |
| `run_actions` | Does several actions in one call and returns one picture at the end |
| `run_code` | Runs a short Python program the model wrote, in a sandbox without network or access to your home folder. Good ones can be saved and reused |
| `set_speed` | From `instant` to `slow`, which glides so you can follow it |

Every action can return a fresh picture in the same call, so the model doesn't have to ask for one.

## Desktops

| Desktop | State |
|---|---|
| niri | Works. I use it every day |
| KDE Plasma 6 | New. Pictures, windows and the popup work in a test session; mouse and typing haven't been tried on a real one yet. [Tell me how it goes](https://github.com/jdan96/qwen-hands/issues) |
| Sway | Pictures, windows and elements work in a test session |
| Hyprland, X11 | Written, not tried on a real one yet |
| macOS | On its way: [pull request #1](https://github.com/jdan96/qwen-hands/pull/1) |

It works with one screen, the one at the top left of your layout. On KDE it can only type characters that are on your keyboard layout, so no emoji there.

## How it works

<p align="center"><img src="docs/how-it-works.svg" width="820" alt="Your model calls qwen_hands.py over MCP. It takes screenshots to see, uses a virtual mouse and keyboard to act, and asks the desktop for its windows and buttons. Moving the mouse or pressing Esc twice stops it."></p>

I built it to let [Qwen](https://github.com/QwenLM/qwen-code), running on my own GPU, use my real desktop. That's where the name comes from.

Most of the time in a task is the model thinking between steps, so the tools are built to save steps: many clicks in one call, a picture back with every action, and small programs for repeated work.

## More

<details>
<summary><b>Other distros, or installing by hand</b></summary>

Install your distro's versions of these, then run `SKIP_PACKAGES=1 ./install.sh`:

- `python-evdev`, `Pillow`, `numpy`, `gcc`, `pkgconf`
- niri, Sway, Hyprland: `grim`, `wtype` and the Wayland development files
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

- **"The stop watcher is not running":** log out and back in. The `input` group only counts from your next login.
- **Every call says you took over:** you stopped it earlier. Wait three seconds, press Enter and ask again.
- **The model says it got no picture:** the model and the app both have to handle pictures. A local model needs its vision part (the `mmproj` file in llama.cpp).
- **KDE doesn't give pictures or windows:** run `./install.sh` again, then log out and in.
- **No popup on niri with Noctalia:** it goes to a Noctalia plugin of mine that isn't in this repo yet.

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
| `QWEN_HANDS_FAKE` | Path of a log file. Nothing real happens; every action is written there |

</details>

<details>
<summary><b>Development</b></summary>

```bash
python3 -m unittest test_qwen_hands test_batch_and_code test_qh_desktop test_qh_sandbox test_review2
python3 bench.py    # how long each tool takes
```

The tests never touch your mouse. To add a desktop, add one class to `qh_desktop.py`. `gym/` starts a hidden Sway session where a model can practise while you keep using your computer; it isn't connected to the server yet.

</details>

<details>
<summary><b>Removing it</b></summary>

```bash
claude mcp remove --scope user qwen-hands
sudo rm /etc/udev/rules.d/60-qwen-hands.rules /etc/modules-load.d/qwen-hands.conf
sudo gpasswd -d "$USER" input    # only if nothing else needs it
rm -f ~/.local/share/applications/qwen-hands-kwin.desktop
rm -rf ~/.config/qwen-hands ~/.local/share/qwen-hands
```

</details>

## License

MIT
