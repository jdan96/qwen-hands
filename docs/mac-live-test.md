# Live test on a Mac (about 5 minutes)

Close anything private first: the test takes pictures of the screen and types.

1. **Permissions.** In the terminal you use for Claude Code:
   `.venv/bin/python check.py`. Every line should say `ok`.
2. **Pointer and watcher.** `.venv/bin/python check.py --mouse`, hands off for
   the first seconds. The pointer goes left, right, centre under a green
   popup; `own events` must say *ignored*. Then move the mouse and press Esc
   when asked: both must be *seen*.
3. **Register** (`./install.sh` prints the command) and start a new Claude
   Code session. Ask:
   > With qwen-hands: open TextEdit, make a new document, type
   > "Año, café, ¿qué? @ € 😀" and a second line, select all, copy, and show
   > me a small picture.

   Check the accents, `@`, `€` and the emoji, and that the text did not land
   in another window.
4. **Focus.** Ask it to list the windows and focus one on another Space, then
   one behind the current one.
5. **Drag, double click, scroll.** Ask it to select a word with a double
   click, to select a line by dragging, and to scroll a long page down and up
   (scroll down must move towards the end).
6. **Elements.** In Safari or Finder: *list the elements and click one by its
   name*. Then the same in Chrome or an Electron app.
7. **Stop by mouse.** Ask for `drag` at speed `slow` across a TextEdit
   document, and keep moving the mouse while it runs. It must stop after two seconds, with the
   button released (move the pointer: nothing may be dragged along).
8. **Stop by Esc.** Ask it to type a long text at speed `slow` and press Esc
   twice. The next action must be refused.
9. **Allow again.** Press Enter right away: still refused. Wait 4 seconds,
   press Enter: it works again.
10. **run_code.** Ask it to move the pointer in a circle with `run_code`, and
    keep moving the mouse from halfway: the program must end after two seconds.
11. **Killed server.** During a slow drag, run
    `pkill -9 -f qwen_hands.py` in another window. The button must be
    released and the popup must go away within 5 seconds.
