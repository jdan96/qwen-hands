<div align="center">

# qwen-hands

**Give any AI model a mouse and a keyboard on your real Linux or Mac desktop.**

A computer-use MCP server: it sees your screen, clicks, types, drags and opens apps. Move the mouse and it waits for you.

![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)
![Linux](https://img.shields.io/badge/Linux-niri%20%7C%20KDE%20Plasma%20%7C%20Sway-ffbc00)
![macOS](https://img.shields.io/badge/macOS-14%2B-999999?logo=apple&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-6b4fbb)

<img src="docs/mines-9s.gif" width="480" alt="An AI wins a game of Minesweeper in 9 seconds through qwen-hands, shown in real time">

<sub>Claude Opus 5.6 wins Minesweeper in 9 seconds. Real screen recording, not sped up.</sub>

</div>

## Why you might like it

- **Works with the model you already use.** Claude Code, Qwen Code, Codex or any other MCP client, with a cloud model or one on your own GPU. It has to read pictures and call tools.
- **Your real desktop.** Your apps, windows and browser, on Wayland or macOS. No virtual machine and no browser plugin.
- **Fast.** A look at the screen takes about 50 ms on my PC. One call can carry a whole plan, so the model spends fewer turns.
- **It clicks by name.** The model can say `click "Continue"` for a button it hasn't seen yet. qwen-hands waits until that button is there, reads the screen and clicks it. On a test desktop, one call books a trip across several pages: 19 steps in about 10 seconds.
- **You stay in charge.** Move the mouse and it lets go at once, then goes on when you are done. Press Esc twice and it stops. A drag is called off with Esc, and only one AI can act at a time.
- **You talk to it on the screen.** It asks there when only you can decide, and says there what it found. Press Ctrl twice to tell it something while it works.

## See it work

**Whole forms in one go.** Claude is asked to book a one-way trip to Lisbon for two, with luggage, a window seat and a vegetarian meal. It fills in five pages of a program it has never used, and books: 12.8 seconds, 2 tool calls, in real time.

<img src="docs/trip-form.gif" width="640" alt="A booking form fills itself in page by page; the clock in the corner stops at 12.8 seconds.">

The same task and others, measured from the request to the last action (median of 3 runs each):

| | Version before | Now |
|---|---|---|
| Book a trip, five pages | 48.6 s, 8 calls | **15.8 s, 3 calls** |
| Change router settings | 13.0 s, 4 calls | **8.8 s, 1 call** |
| Tidy an inbox | 7.7 s, 2 calls | **6.3 s, 1 call** |
| Add a contact | 11.4 s, 1 call | 11.2 s, 1 call |
| Order in a shop | 19.1 s, 5 calls | 18.8 s, 5 calls |

<sub>Claude Opus 5.6, low effort, on test programs with made-up data. In the film, the program tells its labels itself, as many Qt and GTK programs do; in the table it didn't. The pointer and the clock were drawn in afterwards.</sub>

**A window of its own.** The AI plays a game on a desktop of its own, while you go on writing. [How it works](#a-desktop-of-its-own)

<img src="docs/own-window.webp" width="800" alt="Left: a live window in which the AI plays a game. Right: an editor in which somebody writes a list at the same time.">

<sub>Real time, on a test desktop; the typing on the right is simulated. The game is Leaf Blower Revolution, played by a program the AI wrote for it.</sub>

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

Your AI app may ask before it uses a tool. You can click that while qwen-hands works: moving the mouse only makes it wait. On a Mac, answer with the keyboard: two seconds of moving the mouse stop the AI there.

Something not working? `./install.sh --check` tells you what is missing and how to fix it.

## You stay in charge

> [!IMPORTANT]
> **Move the mouse and it waits. Press Esc twice and it stops.** After a stop it does nothing until you press **Enter** in the AI app, at least 3 seconds after its last refused try.

Your own mouse and keyboard keep working the whole time. A small banner shows while the AI has control, with the step it is on. What happens when you take the mouse, on niri, KDE and Sway:

| You | It |
|---|---|
| move the mouse | goes on when you have been still for 1.5 seconds |
| click or scroll in its window | goes on too, if the window still looks the same. If not, it looks again first |
| type something, or go to another window | waits until you click **Go on** in the banner, press Ctrl twice or come back to its window |
| press Ctrl twice while it works | opens a line where you can tell it something. It reads that before it does anything else |
| press Esc twice | stops |

When the task is done the banner stays 3 more seconds with the number of steps and the time. It does not show while the AI only looks at the screen.

The model doesn't have to do anything for a pause: its call takes a little longer.

On GNOME, on X11, on a Mac and without `layer-shell-qt` there is no such pause. There it waits only a moment before each click or key: up to 3 seconds while you use the mouse, up to 15 while you type. Then it puts the pointer back where it was aiming. On a Mac, two seconds of moving the mouse stop it too, because a password field hides Esc from it. (The banner there shows the last key or click.)

Would you rather have your mouse stop it? `QWEN_HANDS_PAUSE=0` does that at the first push. Add `QWEN_HANDS_STOP_AFTER=2`, and only two seconds of using it do.

## It talks to you on the screen

- **It asks.** A question opens in the banner with a soft sound and up to eight choices. Click one, write your own answer, or press Ctrl twice and use the keyboard. An open menu stays open, because the banner takes the keyboard only when you tell it to.
- **It answers.** Its closing words stand in the banner. Longer ones stay in a card until you close it.
- **You reply.** With the [settings for Claude Code](#more) below, the card has a line to write back, and your words go into the chat.

Treat it like handing someone your keyboard: the model can reach whatever you can, and a web page can contain text that tries to trick it. With a cloud model, the pictures of your screen leave your computer. Close what you don't want it to see, and stay near for anything you couldn't undo.

## What it can do

| Tool | What it does |
|---|---|
| `look` | Takes a picture of the screen or the focused window, or zooms into a region |
| `click` / `move` / `drag` / `scroll` | Uses the mouse. `click` takes the words on a button, or one or many places |
| `type_text` / `press` | Types text, into a field by its label if you like, or presses keys like `ctrl+l`. Before the next click it reads whether the text stands in that field, and closes a list of suggestions that has opened over the others |
| `open_app` / `windows` / `focus` | Starts apps, lists windows and switches between them |
| `elements` | Finds buttons and fields by name and numbers them on the picture |
| `run_actions` | Does several actions in one call and returns one picture at the end |
| `ask` | Asks you something on the screen and waits for your answer |
| `fill`, a step of `run_actions` | Fills in a whole form at once, also over several pages or tabs: `{"From": "Paris", "Adults": 3, "Meal": "No meal"}`. It finds each field by its label, opens lists, ticks boxes and goes on to the next page. It never presses a button that sends, pays or deletes |
| `do` | Prepares functions with blanks ("add contact": name, phone, city) and runs them, in one call. After a step that failed, `do(fix=...)` changes only that step and runs the rest. The functions are kept for the next task |
| `go` | Goes to a button or menu entry that isn't in view, along ways it learned from earlier clicks, and checks every screen on the way |
| `run_code` | Runs a short Python program the model wrote, in a sandbox without network or access to your home folder. Good ones can be saved and reused |
| `replay` | Saves the steps of a task that worked and does them again without the model. It finds each button by its label, and stops if that label isn't there |
| `set_speed` | From `instant` to `slow`, which glides so you can follow it |

Every action can return a fresh picture in the same call, so the model doesn't have to ask for one. The last call of a task can say which words will prove that it worked (`finish`), so no extra look is needed. A remark for you (`say`) travels with any plan and costs no extra turn.

Words are also found in pixel fonts and other letters that are hard to read. If they can't be, the AI clicks the place once and says what it reads there, and that program's letters, or a small picture of those words, are known from then on. In a list, a button counts only for the entry it belongs to: if that one has none, the click doesn't go to its neighbour.

What `do`, `go`, `fill` and `click` learn stays on your computer, in `~/.local/share/qwen-hands`. The folder `books` in there holds the names of the buttons, links and tabs of the windows it clicked in, also of web pages, and of forms the labels and what their lists offer, not what was typed. Delete it, and it starts to learn again. Functions, programs and steps that were saved keep the texts they type, and steps also a small picture of each place they click, so don't let it save a login.

## A desktop of its own

On Linux, the AI can also work on a hidden desktop, while you go on with your own mouse and keyboard. It needs `sway`, and one build:

```bash
sudo pacman -S --needed sway && sh hidden/build.sh
claude mcp add --env QWEN_HANDS_HIDDEN_VIEW=1 --scope user qwen-hands-hidden -- python3 "$PWD/qh_hidden.py"
```

A window shows live what happens there, with a line that says what the AI is doing. You only watch: your mouse and keys do nothing in there. Press **Esc twice** in that window to take over. The AI lets go, and your mouse and keyboard work in there. **Right Ctrl**, or the button in the line, lets the AI go on; it learns that the screen may have changed. An AI that works on your own desktop at the same time is not stopped by this: it waits until you are back in its window.

The window opens without taking your focus. On niri, these windows get a row of their own above the others, called "hands", which comes with the first one and goes with the last. On Sway they open on a workspace with that name. On KDE the window opens behind the one you work in, and you find it in the task bar; if you have a virtual desktop called "hands", it opens on that one. I have tried this on KDE only in a test session, and on other desktops not at all. The window needs Wayland.

niri gives a new window the focus for a few milliseconds. This rule in your niri settings prevents even that:

```
window-rule { match app-id="^qwen-hands$"; open-focused false; }
```

A program that should stay open when the AI's session ends, like a game, gets a desktop with a name:

```bash
python3 qh_hidden.py open --name game --size 1920x1080 PROGRAM
python3 qh_hidden.py list          # what runs there, and who has the mouse
python3 qh_hidden.py show game     # its window, if you closed it
python3 qh_hidden.py close game    # asks its programs to close, so they can save
```

The AI works in it if its server has `QWEN_HANDS_HIDDEN_NAME=game`.

Good to know:

- It uses your real files and settings; only the screen, mouse and keyboard are separate.
- A program that is already open on your desktop may open its new window there instead.
- Closing the window doesn't stop the AI. Without an AI at work in there, it closes the programs, like any window.
- When the AI's session ends, the programs it opened are asked to close. If one asks about unsaved work, its window stays until you answer.
- Programs in there make no sound, unless you allow it. This and the size are under Settings below.

## Desktops

| Desktop | State |
|---|---|
| niri | Works. I use it every day |
| KDE Plasma 6 | New. Pictures, windows, the banner and its questions, the window of a hidden desktop and talking to it work in a test session; mouse, typing and two monitors work on the one real desktop tried (Plasma 6.8). Run `python3 check.py --mouse` first: it moves the pointer to three spots, says whether it landed right, and tests the stop. [Tell me how it goes](https://github.com/jdan96/qwen-hands/issues) |
| Sway | Pictures, windows, elements, the banner and its questions work in a test session |
| Hyprland, X11 | Written, not tried on a real one yet |
| macOS 14 or later | New. Opening apps, typing, clicking, dragging, scrolling and `run_code` work on an Apple silicon Mac with macOS 27, the only one tried. A second display and other Spaces haven't been tried |

It works with one screen: the one at the top left of your layout, or the main display on a Mac. On KDE you can choose another with `QWEN_HANDS_SCREEN=DP-1` (names: `kscreen-doctor -o`); a window the AI opens or focuses on another screen is moved to that one. Widgets on the KDE desktop can be clicked by their words, also while a window beside them has the focus. On KDE it can only type characters that are on your keyboard layout, so no emoji there. KWin's "Hide Cursor" effect is off while the AI drives, and a pointer that KWrite, Kate or Konsole hides over its text is brought back within half a second, so you can see where the AI is; your settings stay as they are.

## Talk to it

On Linux you can hold a key, say what you want in English, Spanish or Portuguese, and let go. This is new, and so far it has only been tried with recorded voices. It needs PipeWire, Claude Code and a speech model of 0.33 GB that runs on the processor:

```bash
python3 qh_speak.py --setup
```

Then give it a key. On niri, for example:

```kdl
Scroll_Lock repeat=false { spawn "python3" "/path/to/qwen-hands/qh_speak.py" "--key" "KEY_SCROLLLOCK"; }
```

On KDE Plasma:

1. Open System Settings > Keyboard > Shortcuts, and there Add New > Command or Script.
2. As the command, type `python3 /path/to/qwen-hands/qh_speak.py --key KEY_SCROLLLOCK`, give it a name, and click Add.
3. Click the Add button under "Custom shortcuts", press Scroll Lock, and click Apply.

You can take another key, but `--key` has to name the same one, or it doesn't notice when you let go: `KEY_PAUSE` or `KEY_F9`, for example. With two keys together, such as Meta+Pause, name the last one. On KDE I have only tried this in a test session.

- **It listens only while you hold the key**, or between two short presses. Your voice stays on your computer; the AI gets the text.
- You see the words at the top of your screen while you speak, and the answer there too. When the AI has asked something, your next sentence is the answer to it.
- "Open Firefox" and "click Save" are done at once, without the AI, when it is certain what you mean. The rest goes to the AI, and so does everything that sends, deletes or pays.
- "Move this over there": point with the mouse while you say it (on niri and KDE).
- "No, the other one" interrupts it. Esc forgets what you are saying.
- With `--hidden` at the end it works on [a desktop of its own](#a-desktop-of-its-own).
- It ends five minutes after your last sentence. `QWEN_HANDS_VOICE_STAY=600` makes that ten.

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
- While a password field has the focus, or your terminal's Secure Keyboard Entry is on, macOS hides the keyboard from the stop watcher. Two seconds of mouse movement still stop the AI there, but Esc doesn't, and Enter can't allow it again.
- Clicking by name and `replay` need Tesseract (`brew install tesseract`). Neither has been tried on a Mac yet.
- `run_code` uses Apple's `sandbox-exec`, and the program can't start other programs.
- [docs/mac-live-test.md](docs/mac-live-test.md) is a five-minute test of the rest.

</details>

## How it works

<p align="center"><img src="docs/how-it-works.svg" width="820" alt="Your model calls qwen_hands.py over MCP. It takes screenshots to see, uses a virtual mouse and keyboard to act, and asks the desktop for its windows and buttons. Moving the mouse makes it wait, pressing Esc twice stops it."></p>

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
- `tesseract` and its English language data, for clicking by name and `replay`. Other languages work too if you install their data
- `qml6` and `layer-shell-qt` for the popup
- `python-gobject` and `at-spi2-core` for `elements`
- `sway` for the hidden desktop, and for its window the development files of EGL, GLES, gbm, pango and fontconfig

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
- **Every call says you took over:** you stopped it earlier, maybe without meaning to: Esc twice also counts in another app while a task runs, and on a Mac so do two seconds of moving the mouse. Wait three seconds, press Enter in the AI app and ask again.
- **A saved program fails at `api.elements()`:** that gives a list now, not a text to search in. Ask the model to change the program. `json.loads(api.windows())` works as before, though `api.windows()` is a list now too.
- **The model says it got no picture:** the model and the app both have to handle pictures. A local model needs its vision part (the `mmproj` file in llama.cpp).
- **KDE doesn't give pictures or windows:** run `./install.sh` again, then log out and in.
- **You moved the folder:** run `./install.sh` again and connect your AI app again.
- **Your clipboard changed on niri:** niri can only hand over a picture of a tiled window through the clipboard. qwen-hands puts back what was there (files, a picture or text), but a clipboard manager will also list that picture.
- **"Another AI is using the mouse and keyboard":** only one AI can act at a time. Its turn ends with its task, when you stop it, or 30 seconds after its last action (`QWEN_HANDS_CUE_IDLE`).
- **No popup:** it needs `layer-shell-qt`, and a desktop that supports it. GNOME and X11 don't.

</details>

<details>
<summary><b>Settings</b></summary>

Environment variables for the server:

| Variable | What it does |
|---|---|
| `QWEN_HANDS_SPEED` | `instant`, `fast` (default), `normal` or `slow` |
| `QWEN_HANDS_MAX_SIDE` | Longest side of a picture in pixels, 1280 by default |
| `QWEN_HANDS_CUE_IDLE` | Seconds without an action until the banner says "Idle" and leaves, 30 by default |
| `QWEN_HANDS_SCREEN` | On KDE: which screen the AI uses, such as `DP-1` (names: `kscreen-doctor -o`) |
| `QWEN_HANDS_NO_CUE=1` | No banner, so no pause and no questions on the screen either: the AI only waits a moment while you use the mouse or type |
| `QWEN_HANDS_PAUSE=0` | Moving the mouse stops the AI for good, as it used to |
| `QWEN_HANDS_STOP_AFTER` | Only where there is no pause: seconds of using your mouse or keyboard after which the AI stops, besides Esc twice. `0`: the first push stops it. `off`: it only waits a moment. The default is `off`, `2` on a Mac, and `0` with `QWEN_HANDS_PAUSE=0` |
| `QWEN_HANDS_LOOP=1` | Before a longer way the pointer makes a small loop, so you can see where it is and follow it. Each one takes about half a second. There is none at speed `instant` |
| `QWEN_HANDS_SOUND=0` | No sound with a question |
| `QWEN_HANDS_SHOW=1` | For demos: outlines what is clicked next and moves the pointer slowly enough to follow |
| `QWEN_HANDS_TESSDATA` | Folder with Tesseract's language data, if it isn't in the usual place |
| `QWEN_HANDS_TIMING` | Path of a file that gets one line per call: how long it took and on what |
| `QWEN_HANDS_FAKE` | Path of a log file. Nothing real happens; every action is written there |

For the hidden desktop (`qh_hidden.py`):

| Variable | What it does |
|---|---|
| `QWEN_HANDS_HIDDEN_VIEW=1` | Shows it in a window. With `open` there is always one |
| `QWEN_HANDS_HIDDEN_NAME` | Works in the desktop with that name. If there is none, it starts one |
| `QWEN_HANDS_HIDDEN_SIZE` | Size of its screen, `1600x1000` by default. `1920x1080@120Hz` also sets how often it can draw |
| `QWEN_HANDS_HIDDEN_RESIZE=1` | Its screen gets the size of the window, instead of being scaled to it |
| `QWEN_HANDS_HIDDEN_WORKSPACE` | The workspace on which the window opens, `hands` by default. On KDE only if you have a virtual desktop with that name. Empty: where your desktop puts it |
| `QWEN_HANDS_HIDDEN_BACK` | The keys that give the mouse back to the AI, `Control_R Pause` by default |
| `QWEN_HANDS_HIDDEN_SOUND=1` | Its programs may play sound |
| `QWEN_HANDS_HIDDEN_X=1` | The graphics card draws, even when no window shows it. For games |
| `QWEN_HANDS_HIDDEN_FILM` | A folder that gets a picture of every change, at most ten a second |

**Settings for Claude Code.** They save the first look and the last answer of a task, show the answer on the screen and let you reply there. In my test (three rounds of 20 small jobs) the first two made the jobs about 10% faster. Add them to `~/.claude/settings.json`, with the path of your qwen-hands folder in both `command` lines:

```json
{
  "hooks": {
    "UserPromptSubmit": [{"hooks": [
      {"type": "mcp_tool", "server": "qwen-hands", "tool": "hook",
       "input": {"event": "request", "prompt": "${prompt}"}, "timeout": 10}
    ]}],
    "PostToolUse": [{"matcher": "mcp__qwen-hands__(run_actions|do)", "hooks": [
      {"type": "mcp_tool", "server": "qwen-hands", "tool": "hook",
       "input": {"event": "after", "session": "${session_id}"}, "timeout": 10},
      {"type": "command", "command": "python3 /path/to/qwen-hands/qh_reply.py",
       "asyncRewake": true, "timeout": 86400}
    ]}],
    "Stop": [{"hooks": [
      {"type": "mcp_tool", "server": "qwen-hands", "tool": "hook",
       "input": {"event": "stop", "text": "${last_assistant_message}", "session": "${session_id}"}, "timeout": 10},
      {"type": "command", "command": "python3 /path/to/qwen-hands/qh_reply.py",
       "asyncRewake": true, "timeout": 86400}
    ]}],
    "Interrupt": [{"hooks": [
      {"type": "mcp_tool", "server": "qwen-hands", "tool": "hook",
       "input": {"event": "interrupt"}, "timeout": 10}
    ]}]
  }
}
```

- `UserPromptSubmit` sends the words of the window in front along with your request, only when you mention qwen-hands or it acted in the last 10 minutes.
- `PostToolUse` ends the turn as soon as the end of the task is proven.
- `Stop` tells qwen-hands that the turn is over: the banner says "Done" or shows the answer. Without it, an AI app doesn't tell its MCP servers when a task is over.
- `qh_reply.py` waits in the background while an answer is on the screen and hands your reply to Claude. In the chat you then see "Stop hook feedback" instead of your words.
- `Interrupt` takes a question away when you press Esc in the chat.
- For the [desktop of its own](#a-desktop-of-its-own), add the same entries once more for the server `qwen-hands-hidden`, without `qh_reply.py`: there it can't ask or answer on the screen.

In other AI apps the answer appears when the model uses `finish`, and there is no line to reply. A question that takes longer than the app waits for a tool stays on the screen, and your answer goes along with the next call.

</details>

<details>
<summary><b>Development</b></summary>

```bash
python3 runtests.py # all tests, a minute or two
python3 bench.py    # how long each tool takes
```

The tests never touch your mouse. To add a desktop, add one class to `qh_desktop.py`. `gym/simdesk.py` is a pretend desktop with real windows, so a model can work in it while you keep using your computer. `python3 gym/ask.py results` lets Claude do five everyday tasks there and measures time and mistakes. `run_code` and `replay` are off for that, so the model chooses every step itself. It needs PySide6 and uses your Claude plan. `python3 gym/pause.py` and `python3 gym/talk.py` play a user who takes the mouse, answers and replies, with real windows on the hidden desktop.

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

MIT. The banner's font, [Outfit](https://github.com/Outfitio/Outfit-Fonts), has its own open licence in `font/OFL.txt`.
