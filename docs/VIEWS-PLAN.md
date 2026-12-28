# qwen-hands with a memory: the plan

Draft 2, 2026-12-27. Folded in: `~/Code/qwen-hands/reports/v2-research-repos.md`
(its sections 11 and 12), `v2-research-feedback.md` (its section 11) and our own
runs. Still to come: `v2-research-input-screen.md`.

## Measured so far (pretend desktop, Opus 5.6, jobs 2 to 4 of five programs, one run each)

| | right | the 13 jobs right in all |
|---|---|---|
| A. the AI writes every step | 14 of 15 | 284 s |
| B. drafted after job 1, no AI, guessed names | 7 of 12 | |
| B. with the words of the screens seen | 14 of 15 | 73 s |
| B. the same with the faster hands | 15 of 15 | 65 s |
| C. the AI calls prepared functions (`do`) | 15 of 15 | 170 s |
| C. with the words of the screens seen | 14 of 15 | 184 s |

Preparing costs one AI call per program (4 to 23 s), not counted above.
Known, harmless steps can go without the AI (B); whatever deletes, sends or
pays, and every surprise, goes through it (C).

Preparing inside the first call (27 Dec, Opus low; seconds from the start of the
request to the last action, medians): `do(save, calls)` writes the functions and
does the whole task with them. Four contacts 17.3 -> 10.1 s, one call instead of
three; a later job with the kept function 5-7 s, one call. No gain where nothing
repeats: shop 20.3 -> 20.9, trip 43.7 -> 43.1. `do(fix)` corrects only the step
that failed, runs the rest, and keeps a corrected label in the function. A place
in pixels is refused when another window came in front and what is around the
place looks different (both shop runs without this check went wrong; 7 of 7 right
with it).

Recognising views, first test on real programs (Kate, Dolphin, Ark, System
Settings, Nautilus; 48 screens on a hidden desktop, 37 of them different):
second visit 48 of 48 recognised; third visit with a smaller window and other
files 23 of 48, the rest `unsure`, nearly always because the window showed fewer
labels; no wrong "yes" in 71. Small, and the second visit was an easy one.

## The one idea

It predicts what each action will do. Right: go on, no AI. Wrong: ask the AI
about that one step, and remember the answer. Everything below comes from it.

A **book** belongs to one version of one program. It holds **views** (screens),
the **controls** on each, and the **moves** between them (this control on this
view leads to that view).

Rules
1. No program name, and no rule for one program, anywhere in the code.
2. A saved place is a hint. Nothing is clicked before a quick look confirms it.
3. Unsure means "I don't know this view", never "probably this one".
4. Books stay on this PC. Passwords, typed text and changing content are never saved.
5. A feature stays only if it measurably helps speed or accuracy.
6. In games and benchmarks the model still chooses every move; the book only
   finds places. Runs with and without a book are reported separately.

## What we have, what is missing

| Have (in this copy) | Used for |
|---|---|
| `qh_target.Finder.find` | find a control by its words and wait until it stands still |
| `qh_text.Reader`, `find_boxes`, `in_button` | read text and find buttons in a picture |
| `real_elements` | controls from the accessibility tree |
| `find_spot`, `_match_window` | find a piece of picture again |
| `recorded`, `tool_replay` | the action log the book will learn from |
| `Popup.plan`, `show_aim` | show the coming steps on screen |
| `StopLatch` | notices the user's mouse and keys |
| `gym/simdesk.py`, `gym/nasty.py` | pretend desktop, buttons that change places |

Missing: program versions, recognising a view, the map, routes, surprises,
pausing instead of stopping, questions in the bubble, voice, watching.

## Parts and functions

### 1. `qh_label.py`: whose book is this?
- `program_of(window)`: id and kind from the process (Flatpak, Steam, package, plain file, web page).
- `version_of(program)`: Flatpak version, Steam build number, package version; else size and date of the program file.
- `page_of(window)`: site and page pattern for a browser, without the private part of the address.
- `setting_of(window)`: window size, scale, light or dark. Belongs to stored places and small pictures only, not to a view: words and roles survive all of these.
- `label(window)` -> `Label(program, language)`, with the version it was last confirmed with; cached per process, asked again when the process changes.

### 2. `qh_views.py`: recognise and remember
- Built: `Reading`, `View.compare`, `View.learn`, `where_am_i`. No likeness score: it is the same view only when **every difference is explained** (nothing fixed gone, nothing new, the same kinds of rows, the same number of plain texts per box). Not read is not the same as not there.
- Always compared with all views of the book: when two fit, the answer is `unsure`.
- `read_view(window)` -> `Reading`: `real_elements` with the boxes around each control, the plain texts and the states, and with what was cut off. Comes first: without it the rule cannot run.
- State (ticks, choices, typed text, "Delete *X*?") is kept apart from the view and belongs to the move.
- `Book.open(label)`, `Book.add_view`, `Book.add_move`, `Book.forget`; one SQLite file, readable only by the user.
- `Book.carry_over(old, new)`: after an update, old views become "to be checked", not deleted.
- Private: password fields and typed text are dropped; of plain texts only the number is kept.

### 3. `qh_moves.py`: predict, act, check
- `expect(view, action)` -> the views it led to before, with how often and how long it took.
- `check(expected)` -> `as expected | known but different | surprise`; the full rule every time. Checking only deciding parts passed a wrong view of the same program in 8 to 21% of cases, the full rule in about 1%.
- `learn(before, action, after)`: writes down every action; a move is used only after it was seen twice or came from a checked run.
- A route is a candidate until the result of one run was checked where it is stored. Its key is start view + goal.
- `done_already(goal)`: before the first step, or a replay switches a setting off again.
- A step that failed is not tried again in that run.
- `route(view, goal)`: all known ways that still fit, best first. Keyboard shortcuts are just moves, so the fastest way wins by itself.
- `habits()`: last of all, and only for looking, never for clicking: such transfer hurt wherever it was measured.
- On a stored route a control must be there exactly once: the helpers of `_choose` that pick one of several are off.

### 4. `qh_go.py`: do a task
- `go(steps)`: each step names a control or a view, not a place. Runs until done or surprised.
- `surprise(step, picture)`: gives the AI only that step, the expected and the real view; `resume(answer)` goes on.
- `ahead(step)`: prepares the next look-up while the current action runs.
- New tools for the model, few on purpose: `where` (current view and what can be reached), `go`, `ask`.

### 5. Together with the user
- Built: `qh_pause.py`. A mouse move lets go at once and pauses; when the user is still, the step that was cut short is done again, if the window still looks the same (pictures, then words; with the book it can be `where_am_i()`). Escape twice remains the real stop. Tried with `gym/pause.py`.
- Built: `qh_talk.py`. `ask(question, choices)` in the bubble, answered by click or typing (voice is missing), remarks (`say`), the answer in a card, and a reply that goes into the chat of Claude Code through hooks. Tried with `gym/talk.py`.
- `qh_watch.py`: only when switched on. Feeds the user's own actions into `learn`; `repeating(actions)` notices a pattern and offers the rest.
- `qh_voice.py`: hold a key to talk, local recognition, words go to `go` while the user still speaks. No background service.
- `this_and_there(words, pointer_trail)`: joins "this" and "there" with where the pointer was.

From the feedback report:
- A question needs a sound, a global key, "something else...", and a rule for silence; the bubble never takes the keyboard (that closes menus).
- After a pause: show "going on..." first; wait when the user switched windows.
- One line of plan before a long or new job, a list of what was done after it.
- While the user speaks, only harmless steps start.
- Watching records clicks and pictures only, and only during "watch me": reading the control tree while people work froze their programs.
- Waits of more than a minute go without the AI; several steps without any change mean stuck.

### 6. The hidden desktop
- `qh_hidden.py`: a headless sway with its own bus and virtual pointer, for jobs in programs that are not open. The user's mouse and keyboard stay free. The pointer must exist before the first program starts.
- Built: `python3 qh_hidden.py` is an MCP server like `qwen_hands.py` (first `hidden/build.sh`). Starts in about 0.5 s and ends without leftovers.
- First runs: text typed into Kate was saved exactly; 4 of 5 stored plans right. The fifth clicks fixed points made for another screen size: **a stored plan never holds points**.
- Known limits: a program that is already open on the user's desktop may answer there instead (a browser with the same profile). It uses the user's own files and settings.
- Every desktop has a keeper (`Keeper` in `qh_hidden.py`), a process that owns its sway, bus and programs, asks them to close at the end, and goes when nobody needs it. All talk to it through one socket. X11 programs and games work.
- Its window (`hidden/qh-window`, `qh_window.py`) shows it live from the graphics card: 60 pictures a second for 2 % of a core at 2560x1406, 0 % out of view. The user only watches until they press Esc twice in it; the stop keys mean nothing elsewhere, because they are typing there. An AI on the user's own desktop hears those two Escs too, and only pauses (`in_front()`). Then the hands let go, `look` waits until the mouse is given back, and the first action after that is not done but shows the screen.

### 7. Learning ahead
- `explore(window, budget)`: on the hidden desktop only; goes where predictions are weakest. Opens menus and pages; never sends, deletes, buys, saves or signs in.

## Order, with a test that can fail

| Step | Build | Goes on only if |
|---|---|---|
| 0 | Baseline: 20 tasks timed with today's code; count AI calls | numbers written down before any change |
| 1 | Label + recognise views | no wrong "yes" in 3,000 comparisons **with look-alikes** (one control removed, renamed, moved, a message or dialog on top, a reading cut off); at least 90% found from the third visit on; reading timed on its own |
| 2 | Moves + check + `go` | known tasks: at least 2.5x faster than step 0 with the preparing counted, and no more errors |
| 3 | Change tests: moved button, new version, other size, scrolled list, pop-up in the way | 0 wrong clicks; it says it is surprised |
| 4 | Programs never used in development | fewer AI calls on the second visit, without any code change |
| any time | Hidden desktop for whole jobs (needs no book) | the 20 jobs run there with no more errors; the user's pointer never moves |
| any time | Pause and go on, `ask` with sound and key: simple versions (need no book) | live test with the user |
| 5 | The same with the book: knows where it is after a pause | live test with the user |
| 6 | Voice, then watching and offering the rest | live test with the user |
| 7 | `explore`, `this_and_there`, `habits` | each measured alone |

The numbers in step 1 to 3 are targets, not results.

If step 1 fails, stop and rethink: everything else stands on it.

## Known risks
- **Two screens that look alike** (a delete question for another file): the deciding words must be compared, not only the layout.
- **One view with much changing content**: too strict and nothing is recognised, too loose and it clicks wrongly. Hence `unsure`.
- **Picture-only programs**: words and pictures only, so expect more surprises there.
- **The screen changes by itself** (a game round ends, a message arrives): checked right before the click, not only after the last action.
- **First visit**: one look cannot tell fixed from changing. Controls count first, the rest after a second visit.
- **Speed of the check**: if it costs more than it saves on short tasks, skip the book for them.
- **No accessibility tree in the pretend desktop yet**: to be checked before step 1.
