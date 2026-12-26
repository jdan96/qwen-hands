# qwen-hands with a memory: the plan

Draft 1, 2026-12-27. Research reports still to be folded in:
`~/Code/qwen-hands/reports/v2-research-feedback.md` and `v2-research-repos.md`.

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
- `setting_of(window)`: window size, scale, language, light or dark.
- `label(window)` -> `Label(program, version, setting)`; cached per process, asked again when the process changes.

### 2. `qh_views.py`: recognise and remember
- `parts_of(picture, elements)`: controls with role, words, small picture, place relative to the nearest window edge.
- `split(parts, earlier)`: which parts are fixed and which change, by comparing visits.
- `sketch(parts)`: a small fingerprint of the fixed parts, quick to compare.
- `same_view(a, b)` -> `yes | no | unsure`, with the reason.
- `where_am_i(window)` -> `View` or `None`: expected view first, then its neighbours, then the whole book.
- `Book.open(label)`, `Book.add_view`, `Book.add_move`, `Book.forget`; one SQLite file, readable only by the user.
- `Book.carry_over(old, new)`: after an update, old views become "to be checked", not deleted.
- `private(part)`: password fields and typed text are dropped; text that is not a control is kept only as a salted hash until it proves to be fixed.

### 3. `qh_moves.py`: predict, act, check
- `expect(view, action)` -> the views it led to before, with how often and how long it took.
- `check(expected)` -> `as expected | known but different | surprise`; looks only at the deciding parts.
- `learn(before, action, after)`: called after every action of any tool, also in normal use.
- `route(view, goal)`: shortest known way by time and reliability. Keyboard shortcuts are just moves, so the fastest way wins by itself.
- `habits()`: moves that held in many programs (Escape closes a pop-up), as weak first guesses in a new one.

### 4. `qh_go.py`: do a task
- `go(steps)`: each step names a control or a view, not a place. Runs until done or surprised.
- `surprise(step, picture)`: gives the AI only that step, the expected and the real view; `resume(answer)` goes on.
- `ahead(step)`: prepares the next look-up while the current action runs.
- New tools for the model, few on purpose: `where` (current view and what can be reached), `go`, `ask`.

### 5. Together with the user
- `StopLatch` gets a third state, `waiting`: a mouse move lets go at once and pauses; when the user is still, `where_am_i()` decides how to go on. Escape twice remains the real stop.
- `ask(question, choices)`: in the bubble, answered by click, typing or voice.
- `qh_watch.py`: only when switched on. Feeds the user's own actions into `learn`; `repeating(actions)` notices a pattern and offers the rest.
- `qh_voice.py`: hold a key to talk, local recognition, words go to `go` while the user still speaks. No background service.
- `this_and_there(words, pointer_trail)`: joins "this" and "there" with where the pointer was.

### 6. Learning ahead
- `explore(window, budget)`: on the hidden desktop only; goes where predictions are weakest. Opens menus and pages; never sends, deletes, buys, saves or signs in.

## Order, with a test that can fail

| Step | Build | Goes on only if |
|---|---|---|
| 0 | Baseline: 20 tasks timed with today's code; count AI calls | numbers written down before any change |
| 1 | Label + recognise views | on held-back screens: no wrong "yes" in 500 comparisons, at least 90% of known views found, under 150 ms |
| 2 | Moves + check + `go` | known tasks: at least 5x faster than step 0 with no more errors |
| 3 | Change tests: moved button, new version, other size, scrolled list, pop-up in the way | 0 wrong clicks; it says it is surprised |
| 4 | Programs never used in development | fewer AI calls on the second visit, without any code change |
| 5 | Pause and go on, `ask` in the bubble | live test with the user |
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
