<div align="center">

# qwen-hands

Give a local model a mouse and a keyboard.

An MCP server in a single Python file. It lets an AI see your screen and click, type and drag on a Linux desktop running [niri](https://github.com/YaLTeR/niri) on Wayland.

![Python 3](https://img.shields.io/badge/python-3-3776AB?logo=python&logoColor=white)
![Wayland](https://img.shields.io/badge/Wayland-niri-ffbc00)
![MCP](https://img.shields.io/badge/MCP-stdio-6b4fbb)
![Tests](https://img.shields.io/badge/tests-146%20passing-2ea44f)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

<img src="docs/minesweeper.gif" width="440" alt="An AI wins a game of Minesweeper by clicking through qwen-hands, shown at double speed">

<sub>An AI winning Mines (8×8) through qwen-hands. The game took 43 seconds; the clip plays at 2×.</sub>

</div>

---

## Why

Most "computer use" tools are tied to one cloud model, one OS, or a browser. I wanted the model running on my own GPU ([Qwen](https://github.com/QwenLM/qwen-code) on llama.cpp) to drive my real desktop: open an app, look at it, click the right thing, and stop the moment I touch the mouse.

It speaks plain MCP over stdin/stdout, so any MCP client can use it. Qwen Code is just the one I use.

## How it works

```mermaid
flowchart LR
    M["Model<br/>(Qwen Code or any MCP client)"] -- "tools/call" --> H["qwen_hands.py"]
    H -- "picture + text" --> M
    H --> G["grim<br/>screenshots"]
    H --> U["uinput device<br/>pointer glides and clicks"]
    H --> W["wtype<br/>keys and text"]
    H --> N["niri msg<br/>windows and focus"]
    H --> A["AT-SPI<br/>buttons by name"]
```

All coordinates are pixels of the last picture the model saw. If it zoomed into a region, (0,0) is that region's corner. The server maps them back to the screen, so the model never needs to know the real resolution.

## Tools

| Tool | What it does |
|---|---|
| `look` | Screenshot of the screen, or zoom into a region |
| `windows` / `focus` | List windows; bring one to the front by id |
| `open_app` | Start a program, detached |
| `move` / `click` / `drag` / `scroll` | Pointer actions. `click` takes a list of points, so one call can make many clicks |
| `type_text` / `press` | Type text (accents, emoji and newlines work) or press keys like `ctrl+l` or `super+o` |
| `elements` | Buttons and fields from the accessibility tree, with numbered marks drawn on the picture |
| `set_speed` | `instant`, `fast`, `normal` or `slow`. Slow shows a smooth glide, nice to watch |

Acting tools take `look_after`, which returns a fresh picture in the same call instead of needing a second `look`.

## You stay in charge

> [!IMPORTANT]
> **Move the mouse or press Esc twice** and qwen-hands stops at once. Every action after that is refused until you press **Enter**.

The pointer is its own virtual device, so your real mouse and keyboard keep working the whole time. A held button is always released, even if something crashes.

There's an optional on-screen bubble ("Qwen is using your mouse") that stays up while the model works and turns red when you stop it. It talks to a [Noctalia](https://github.com/noctalia-dev/noctalia-shell) plugin on my setup. Without one it does nothing; `QWEN_HANDS_NO_CUE=1` turns it off.

## Setup

You need Linux with niri, plus:

- `python-evdev` and `Pillow` (the distro packages are fine)
- `grim` and `wtype`
- write access to `/dev/uinput` (for example a udev rule for your user's group)
- for `elements`: AT-SPI (`python-gobject`, `at-spi2-core`) with toolkit accessibility turned on

Then register it with your client. For Qwen Code, in `~/.qwen/settings.json`:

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

## Tips for the model

What worked best when playing Mines:

1. Focus the window by id first. A stray keypress can end up in the wrong app.
2. Zoom into the part that matters (`look` with a region). Small cells read much better.
3. Put all the safe clicks into one `click` call at `instant` speed.

## Limits

- niri only, for now (window list and focus go through `niri msg`).
- One screen.
- On Wayland, AT-SPI gives positions relative to the window, so `elements` boxes are not yet in screen coordinates. A fix is in progress.

## How it was made

The local Qwen model wrote most of this code, working from a spec and a task queue. Claude reviewed it and fixed the bugs that only show up on a real desktop. The Minesweeper game in the GIF was played by Claude Haiku through these tools. Getting the local model to win on its own is the next goal.

## License

MIT
