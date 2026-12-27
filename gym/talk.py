#!/usr/bin/env python3
"""The conversation in the bubble (qh_talk.py), on the hidden desktop with
real windows and a simulated user:

    python3 gym/talk.py [NAME ...]      prints one line per case

Every case also looks at what the windows got: nothing that was meant for the
bubble, and nothing twice."""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lab  # noqa: E402
import pause  # noqa: E402
from pause import LONG, same  # noqa: E402

CASES = []
MIDDLE = lab.SIZE[0] // 2
CHOICES = ["The later one", "The first one", "Both"]


def case(func):
    CASES.append(func)
    return func


def row(n, lines=1):
    """Where choice `n` (from 1) of a question with so many lines is."""
    return MIDDLE - 80, 6 + 11 + 20 * lines + 10 + 36 * (n - 1) + 18


def up(s, seconds=6):
    """Wait until the card stands there; its height."""
    tall = lab.until(lambda: s.heard("tall") and s.heard("tall")[-1] > 60 and
                     s.heard("tall")[-1], seconds)
    assert tall, "no card"
    time.sleep(0.35)  # it opens
    return tall


def heard(s, key):
    """What the bubble has told the server, from its log."""
    out = []
    for line in s.log().splitlines():
        if line.startswith("bubble says ") and key in line:
            out.append(json.loads(line[12:]).get(key))
    return [v for v in out if v is not None]


pause.Scene.heard = heard


def ask(s, **more):
    s.number = s.hands.start("ask", **dict({
        "question": "Which invoice?", "choices": CHOICES}, **more))
    return up(s)


def untouched(s):
    for w in (s.a, s.b):
        got = w.events("press", "key", "wheel")
        assert not got, "%s got %r" % (w.title, got[:5])


# -- a question ----------------------------------------------------------------

@case
def answered_by_a_click(s):
    ask(s)
    lab.shot(s.folder + "/ask.png")
    same(lab.focused(), "Orders", "the keyboard while it asks")
    s.user.click(*row(2))
    said, wrong, _ = s.told(3)
    same((said, wrong), ("The user chose: “The first one”.", False), "answer")
    untouched(s)
    # and the hands go on by themselves
    said, wrong, _ = s.hands.call("click", text="Save")
    assert not wrong, said
    same(s.a.holds()["saved"], 1, "saved")


@case
def answered_by_a_key(s):
    ask(s)
    s.user.twice("ctrl")
    assert lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 2), \
        "no keyboard"
    time.sleep(0.1)
    lab.shot(s.folder + "/keys.png")
    s.user.key("3")
    said, wrong, _ = s.told(3)
    same(said, "The user chose: “Both”.", "answer")
    # the window has the keyboard again: text without a field lands there
    s.hands.call("click", field="Name", look_after=False)
    said, wrong, _ = s.hands.call("type_text", text="Ana")
    assert not wrong, said
    same(s.a.holds()["name"], "Ana", "typed after it")
    for w in (s.a, s.b):
        keys = [e["text"] for e in w.events("key") if e["text"] == "3"]
        assert not keys, "%s got the answer" % w.title


@case
def answered_in_their_own_words(s):
    ask(s)
    s.user.click(*row(4))  # Something else...
    assert lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 2), \
        "no keyboard"
    s.user.type("neither, ask Ana", 0.02)
    time.sleep(0.15)
    lab.shot(s.folder + "/words.png")
    assert s.number not in s.hands.answers, "sent too early"
    s.user.key("enter")
    said, wrong, _ = s.told(3)
    same((said, wrong), ("The user answered in their own words: “neither, "
                         "ask Ana”.", False), "answer")
    untouched(s)


@case
def without_choices(s):
    ask(s, question="What is the name of the folder?", choices=[])
    s.user.twice("ctrl")
    lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 2)
    s.user.type("taxes", 0.02)
    s.user.key("enter")
    said, _, _ = s.told(3)
    same(said, "The user answered in their own words: “taxes”.", "answer")


@case
def nobody_answers(s):
    """The rule for silence: the first choice, after the time that was said."""
    start = time.monotonic()
    ask(s, wait_s=3)
    time.sleep(1.2)
    lab.shot(s.folder + "/wait.png")
    said, wrong, _ = s.told(6)
    took = s.hands.answers[s.number][0] - start
    assert "did not answer" in said and CHOICES[0] in said and not wrong, said
    return "after %.1f s" % took


@case
def it_comes_up_under_the_pointer(s):
    """A click that was on its way to something else is no answer, and a
    pointer that lies there does not hold up the rule for silence."""
    s.user.jump(MIDDLE - 80, 65)  # where the first choice will be
    s.number = s.hands.start("ask", question="Which invoice?",
                             choices=CHOICES, wait_s=2)
    lab.until(lambda: s.heard("tall") and s.heard("tall")[-1] > 60, 6)
    s.user.click()
    start = time.monotonic()
    said, _, _ = s.told(6)
    assert "did not answer" in said, said
    same(s.heard("pick"), [], "picked")
    return "after %.1f s" % (time.monotonic() - start)


@case
def they_are_about_to_answer(s):
    """Whoever moves the mouse on it gets the time they need."""
    ask(s, wait_s=2)
    for i in range(16):
        s.user.move(row(1)[0] + 20 * (i % 2), row(1)[1] + i, 0.2)
    assert s.number not in s.hands.answers, "it did not wait"
    s.user.click(*row(3))
    same(s.told(3)[0], "The user chose: “Both”.", "answer")


@case
def a_menu_stays_open(s):
    """A question comes up while the user has a menu open."""
    s.hands.call("move", x=100, y=100, look_after=False)
    s.user.click(125, 134, 0.3)  # View, in the window's menu bar
    assert lab.until(lambda: s.a.events("menu"), 2), "no menu"
    ask(s)
    time.sleep(1.0)
    lab.shot(s.folder + "/menu.png")
    same([m["open"] for m in s.a.events("menu")], [1], "the menu")
    s.user.key("esc")
    lab.until(lambda: len(s.a.events("menu")) > 1, 2)
    s.user.click(*row(1))
    same(s.told(3)[0], "The user chose: “The later one”.", "answer")


@case
def clicks_go_through_and_do_not(s):
    """The banner lets the user's clicks through to what is under it; its
    button and the card take theirs, and what lies beside the card does not."""
    under = lab.Window("Under", (400, 0, 800, 118), s.folder, "form")
    try:
        lab.sway('[title="^Orders$"] focus')
        s.plan(("type_text", {"field": "Name", "text": LONG}),
               ("click", {"text": "Save"}))
        s.typing()
        s.user.click(700, 26)
        assert lab.until(lambda: under.events("press"), 2), "not through it"
        p = under.events("press")[0]
        same((p["x"], p["y"]), (300, 26), "the click")
        time.sleep(0.6)  # now it offers to go on
        lab.shot(s.folder + "/button.png")
        s.user.click(MIDDLE + 195, 26)
        s.told(8)
        same(s.a.holds()["saved"], 1, "saved")
        same(len(under.events("press")), 1, "clicks under the button")
        ask(s)
        s.user.click(700, 24)  # on the question's words
        s.user.click(800 + 233 + 8, 60)
        lab.until(lambda: len(under.events("press")) > 1, 2)
        same([(p["x"], p["y"]) for p in under.events("press")[1:]],
             [(641, 60)], "clicks at the card")
        same(s.heard("pick"), [], "picked")
    finally:
        under.close()


@case
def a_plan_goes_on_after_the_first_choice(s):
    s.plan(("type_text", {"field": "Name", "text": "Ana"}),
           ("ask", {"question": "Shall I save it?",
                    "choices": ["Save it", "Not yet"]}),
           ("click", {"text": "Save"}),
           ("type_text", {"field": "City", "text": "Leon"}))
    up(s)
    s.quiet(time.monotonic(), 1.0)
    s.user.click(*row(1))
    rest = time.monotonic()
    said, wrong, _ = s.told(8)
    assert not wrong and "ran 4 actions" in said, said
    same((s.a.holds()["name"], s.a.holds()["city"], s.a.holds()["saved"]),
         ("Ana", "Leon", 1), "the form")
    return "went on %.2f s after the click" % (
        min(t for t, _ in s.hands.sent(rest)) - rest)


@case
def a_plan_stops_at_another_answer(s):
    s.plan(("type_text", {"field": "Name", "text": "Ana"}),
           ("ask", {"question": "Shall I save it?",
                    "choices": ["Save it", "Not yet"]}),
           ("click", {"text": "Save"}))
    up(s)
    s.user.click(*row(2))
    said, wrong, _ = s.told(8)
    assert "has its answer" in said and "“Not yet”" in said and not wrong, said
    same(s.a.holds()["saved"], 0, "saved")
    said, wrong, _ = s.hands.call("do", fix={})
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), ("Ana", 1), "after fix")


@case
def they_look_something_up_first(s):
    """Another window, a scroll there, back to the question: the plan goes on
    in its own window."""
    s.plan(("type_text", {"field": "Name", "text": "Ana"}),
           ("ask", {"question": "Shall I save it?",
                    "choices": ["Save it", "Not yet"]}),
           ("click", {"text": "Save"}))
    up(s)
    s.user.click(1150, 500, 0.3)
    s.user.wheel(-3)
    time.sleep(2.5)  # reads
    same(lab.focused(), "Mail", "in front")
    s.user.click(*row(1))
    said, wrong, _ = s.told(8)
    assert not wrong, said
    same(s.a.holds()["saved"], 1, "saved")
    same(len(s.b.events("press")), 1, "clicks in the other window")


@case
def stopped_instead(s):
    ask(s)
    s.user.twice("esc")
    said, wrong, _ = s.told(3)
    assert wrong and "The user took over" in said, said
    time.sleep(0.3)
    lab.shot(s.folder + "/stopped.png")
    untouched_but_esc(s)


def untouched_but_esc(s):
    for w in (s.a, s.b):
        got = w.events("press", "wheel")
        assert not got, "%s got %r" % (w.title, got[:5])


@case
def an_app_that_does_not_wait(s):
    """The call must come back; the answer goes with the next one."""
    ask(s)
    said, wrong, _ = s.told(8)
    assert wrong and "NO ANSWER YET" in said, said
    s.user.click(*row(2))
    time.sleep(0.4)
    said, wrong, _ = s.hands.call("look")
    assert "To your question “Which invoice?”: The user chose: “The first " \
        "one”." in said and not wrong, said


an_app_that_does_not_wait.hands = {"env": {"LAB_PATIENCE": "4"}}


@case
def the_same_question_goes_on_waiting(s):
    ask(s)
    cards = len(s.heard("tall"))
    said, _, _ = s.told(8)
    assert "NO ANSWER YET" in said, said
    s.number = s.hands.start("ask", question="Which invoice?", choices=CHOICES)
    time.sleep(0.5)
    same(len(s.heard("tall")), cards, "the card was built anew")
    s.user.click(*row(3))
    same(s.told(3)[0], "The user chose: “Both”.", "answer")


the_same_question_goes_on_waiting.hands = {"env": {"LAB_PATIENCE": "4"}}


@case
def another_call_meanwhile(s):
    """Claude Code goes on after two minutes: a look must not wait behind the
    question, nor end it."""
    ask(s)
    start = time.monotonic()
    said, wrong, pictures = s.hands.call("look")
    same((wrong, pictures), (False, 1), "the look")
    took = time.monotonic() - start
    s.hands.call("hook", event="request",
                 prompt="<task-notification>\n<task-id>x</task-id>")
    assert s.number not in s.hands.answers, "it did not wait"
    s.user.click(*row(1))
    same(s.told(3)[0], "The user chose: “The later one”.", "answer")
    return "the look took %.2f s" % took


@case
def it_goes_on_without_the_answer(s):
    ask(s)
    said, wrong, _ = s.hands.call("click", text="Save")
    assert not wrong, said
    said, wrong, _ = s.told(3)
    assert wrong and "went on without" in said, said
    same(s.a.holds()["saved"], 1, "saved")


@case
def they_write_in_the_chat_instead(s):
    ask(s)
    s.hands.call("hook", event="request", prompt="blue, please")
    said, wrong, _ = s.told(3)
    assert wrong and "written to you in the chat" in said, said


@case
def the_app_gives_up_on_the_question(s):
    ask(s)
    s.hands.send({"jsonrpc": "2.0", "method": "notifications/cancelled",
                  "params": {"requestId": s.number}})
    lab.until(lambda: s.heard("tall")[-1] == 0, 2)
    same(s.heard("tall")[-1], 0, "the card")
    assert s.number not in s.hands.answers, "an answer nobody wants"
    said, wrong, _ = s.hands.call("click", text="Save")
    assert not wrong, said


@case
def the_turn_ends_before_the_answer(s):
    """The question stays, and the answer wakes the chat."""
    ask(s)
    s.told(8)
    p = waiter()
    end(s, "I have asked you on the screen.")
    time.sleep(1.5)
    lab.shot(s.folder + "/still.png")
    s.user.click(*row(2))
    same(p.wait(3), 2, "exit code")
    same(p.stderr.read(), "To your question “Which invoice?”: The user chose: "
         "“The first one”.", "what the AI is told")
    time.sleep(0.4)
    lab.shot(s.folder + "/thinks.png")


the_turn_ends_before_the_answer.hands = {"env": {"LAB_PATIENCE": "4"}}


@case
def nobody_reads_the_answer(s):
    """The turn is over and this app has no way into its chat: it says so."""
    ask(s)
    s.told(8)
    s.hands.call("hook", event="stop")  # no session: no way
    time.sleep(1.0)
    s.user.click(*row(2))
    time.sleep(0.6)
    lab.shot(s.folder + "/noted.png")
    assert lab.until(lambda: not lab.bubbles(), 8), "it did not leave"
    said, _, _ = s.hands.call("windows")
    assert "“The first one”" in said, said


nobody_reads_the_answer.hands = {"env": {"LAB_PATIENCE": "4"}}


@case
def the_server_ends_and_the_question_goes(s):
    ask(s)
    s.told(8)
    time.sleep(3.5)  # the task is over for the banner
    assert lab.bubbles(), "the question has gone too early"
    s.hands.it.stdin.close()
    assert lab.until(lambda: not lab.bubbles(), 4), "it did not close"


the_server_ends_and_the_question_goes.hands = {
    "env": {"LAB_PATIENCE": "4", "QWEN_HANDS_CUE_IDLE": "2"}}


@case
def the_turn_ends_while_the_call_waits(s):
    """As Claude Code does after two minutes: its closing words must not
    replace the question."""
    ask(s)
    end(s, "I have asked you on the screen, and will go on when you answer.")
    time.sleep(1.5)
    assert 0 not in s.heard("tall"), "the question has gone"
    assert s.number not in s.hands.answers, "it did not wait"
    s.user.click(*row(2))
    same(s.told(3)[0], "The user chose: “The first one”.", "answer")


@case
def the_hands_do_not_answer_themselves(s):
    """They act again although the question is open: it goes first."""
    ask(s)
    s.told(8)
    s.hands.call("click", points=[[v * 0.8 for v in row(2)]],
                 look_after=False)
    time.sleep(0.4)
    same(s.heard("pick"), [], "picked")
    said, _, _ = s.hands.call("windows")
    assert "chose" not in said, said


the_hands_do_not_answer_themselves.hands = {"env": {"LAB_PATIENCE": "4"}}


@case
def it_goes_on_while_they_write_the_answer(s):
    """Not under their fingers: the step waits until the line is sent."""
    ask(s)
    s.user.twice("ctrl")
    time.sleep(0.15)
    s.user.type("the blue", 0.03)
    number = s.hands.start("click", text="Save")
    time.sleep(2.5)
    assert number not in s.hands.answers, "it did not wait"
    same(s.a.holds()["saved"], 0, "saved")
    s.user.type(" one", 0.03)
    s.user.key("enter")
    same(s.told(4)[0], "The user answered in their own words: “the blue "
         "one”.", "answer")
    said, wrong, _ = s.hands.told(number, 5)
    assert not wrong, said
    same(s.a.holds()["saved"], 1, "saved")
    for w in (s.a, s.b):
        same([e for e in w.events("key") if e["text"]], [], w.title)


@case
def two_ais_at_once(s):
    """Another server asks as well: only the newer card is seen, the older one
    comes back after it. While the other one acts, neither is in its way."""
    ask(s)
    s.told(8)
    s.hands.call("hook", event="interrupt")  # its turn is over...
    s.number = s.hands.start("ask", question="Which one now?", choices=["A"])
    s.told(8)
    s.hands.call("hook", event="stop", session="x")  # ...and the mouse free
    time.sleep(0.6)
    folder = s.folder + "/other"
    os.makedirs(folder)
    other = lab.Hands(folder, env={"LAB_PATIENCE": "4"})
    try:
        said, wrong, _ = other.call("click", text="Save")
        assert not wrong, said
        same(s.a.holds()["saved"], 1, "saved")
        number = other.start("ask", question="Mine?", choices=["B", "C"])
        time.sleep(1.5)
        lab.shot(s.folder + "/two.png")
        other.user.click(*row(2))
        same(other.told(number, 4)[0], "The user chose: “C”.", "answer")
        same(s.heard("pick"), [], "picked in the older one")
        other.call("hook", event="stop")
        time.sleep(1.5)
        lab.shot(s.folder + "/back.png")
        s.user.click(*row(1))
        lab.until(lambda: s.heard("pick"), 2)
        same(s.heard("pick"), [0], "picked in the older one, then")
    finally:
        other.close()


two_ais_at_once.hands = {"env": {"LAB_PATIENCE": "3"}}


@case
def another_ai_acts_while_they_write(s):
    """The line does not vanish under their fingers, and what that one types
    does not get into it."""
    s.hands.call("click", text="Next")
    s.hands.call("click", text="Back")
    ask(s)
    s.user.twice("ctrl")
    time.sleep(0.15)
    s.user.type("the blue", 0.03)
    time.sleep(1.5)  # its turn with the mouse ends 1 s after its last step
    folder = s.folder + "/other"
    os.makedirs(folder)
    other = lab.Hands(folder)
    try:
        number = other.start("type_text", field="Name", text="for a window")
        time.sleep(2.5)  # longer than the hands wait for a mouse at rest
        lab.shot(s.folder + "/both.png")
        assert number not in other.answers, "it did not wait"
        s.user.type(" one", 0.03)
        s.user.key("enter")
        same(s.told(4)[0], "The user answered in their own words: “the blue "
             "one”.", "answer")
        said, wrong, _ = other.told(number, 5)
        assert not wrong, said
        same(s.a.holds()["name"], "for a window", "the field")
        same(s.b.events("key"), [], "the other window's keys")
    finally:
        other.close()


another_ai_acts_while_they_write.hands = {
    "env": {"QWEN_HANDS_CUE_IDLE": "1"}}


# -- the user tells the AI something ---------------------------------------------

def tell(s, words):
    s.user.twice("ctrl")
    assert lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 3), \
        "no keyboard"
    s.user.type(words, 0.02)
    time.sleep(0.1)


@case
def told_while_it_acts(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("click", {"text": "Save"}))
    s.typing()
    tell(s, "leave the city empty")
    lab.shot(s.folder + "/tell.png")
    s.quiet(time.monotonic(), 2.5)  # as long as they write it waits
    s.user.key("enter")
    said, wrong, _ = s.told(3)
    assert "The user wrote to you on the screen: “leave the city empty”." in \
        said and "do(fix={})" in said, said
    same(s.a.holds()["saved"], 0, "saved")
    said, wrong, _ = s.hands.call("do", fix={})
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), (LONG, 1), "the form")
    same(s.b.events("key"), [], "the other window")


@case
def nothing_to_tell(s):
    """Esc: on it goes, as planned."""
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("click", {"text": "Save"}))
    s.typing()
    s.user.twice("ctrl")
    lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 3)
    s.user.key("esc")
    said, wrong, _ = s.told(8)
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), (LONG, 1), "the form")


@case
def told_while_it_thinks(s):
    """The plan it made meanwhile is not carried out blindly."""
    s.hands.call("click", field="Name")
    tell(s, "wait with that")
    s.user.key("enter")
    time.sleep(0.4)
    s.plan(("type_text", {"field": "Name", "text": "Ana"}),
           ("click", {"text": "Save"}))
    said, wrong, _ = s.told(5)
    assert wrong and "“wait with that”" in said, said
    same((s.a.holds().get("name", ""), s.a.holds()["saved"]), ("", 0),
         "the form")
    said, wrong, _ = s.hands.call("do", fix={})
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), ("Ana", 1), "the form")


@case
def the_button_goes_on(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("click", {"text": "Save"}))
    pause.leave(s)
    time.sleep(0.5)
    lab.shot(s.folder + "/offer.png")
    same(lab.focused(), "Mail", "in front")
    s.user.click(MIDDLE + 195, 26)
    rest = time.monotonic()
    said, wrong, _ = s.told(8)
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), (LONG, 1), "the form")
    pause.only_hello(s)
    return "went on %.2f s after the click" % (
        min(t for t, _ in s.hands.sent(rest)) - rest)


# -- the answer --------------------------------------------------------------------

ANSWER = ("Your three invoices are saved.\n\nMarch was listed twice with "
          "different totals, so I kept the later one (412.50) and left the "
          "other in the mailbox.")


def end(s, text, session="lab", wait=0.0):
    """The end of a turn, as Claude Code's hook says it."""
    time.sleep(wait)
    return s.hands.call("hook", event="stop", text=text, session=session)


@case
def a_long_answer_stays(s):
    s.hands.call("click", text="Save")
    same(end(s, ANSWER)[0], "{}", "the hook")
    up(s)
    lab.shot(s.folder + "/answer.png")
    same(lab.focused(), "Orders", "the keyboard")
    time.sleep(5)  # longer than the banner stays after a task
    assert lab.bubbles(), "it has gone"
    before = len(s.a.events("press")) + len(s.b.events("press"))
    s.user.click(MIDDLE - 400, 340)  # beside it: that is for the window
    lab.until(lambda: len(s.a.events("press")) + len(s.b.events("press"))
              > before, 1)
    same(len(s.a.events("press")) + len(s.b.events("press")), before + 1,
         "a click beside it")
    s.user.click(MIDDLE + 233 - 25, 28)  # x
    assert lab.until(lambda: not lab.bubbles(), 2), "it did not close"
    same(len(s.a.events("press")) + len(s.b.events("press")), before + 1,
         "the click on x")


@case
def a_short_answer_stands_in_the_banner(s):
    s.hands.call("click", text="Save")
    end(s, "Saved **three** invoices.")
    time.sleep(0.5)
    lab.shot(s.folder + "/short.png")
    same(s.heard("tall"), [], "a card")
    start = time.monotonic()
    assert lab.until(lambda: not lab.bubbles(), 12), "it did not go"
    return "it stood there for %.1f s" % (time.monotonic() - start + 0.5)


@case
def no_answer_when_the_hands_did_nothing(s):
    """Other work in the same chat is no business of the bubble."""
    s.hands.call("windows")
    end(s, ANSWER)
    time.sleep(1.5)
    same(lab.bubbles(), [], "bubbles")


@case
def proven_with_a_long_sentence(s):
    s.plan(("type_text", {"field": "Name", "text": "Ana"}),
           ("click", {"text": "Next"}), finish={
               "when": "Line 1 of page 2", "say": ANSWER})
    said, wrong, _ = s.told(8)
    same((said, wrong), ("TASK DONE: " + ANSWER, False), "the result")
    up(s)
    lab.shot(s.folder + "/proven.png")
    time.sleep(4.5)
    assert lab.bubbles(), "it has gone"


@case
def the_answer_goes_when_the_hands_act_again(s):
    s.hands.call("click", text="Save")
    end(s, ANSWER)
    up(s)
    s.hands.call("click", text="Save")
    time.sleep(0.3)
    lab.shot(s.folder + "/again.png")
    same(s.a.holds()["saved"], 2, "saved")
    same(len(lab.bubbles()), 1, "bubbles")


@case
def the_server_ends_and_the_answer_stays(s):
    s.hands.call("click", text="Save")
    end(s, ANSWER)
    up(s)
    s.hands.it.stdin.close()
    s.hands.it.wait(5)
    time.sleep(5)
    assert lab.bubbles(), "it has gone"
    lab.shot(s.folder + "/orphan.png")
    s.user.tell = lambda line: None  # nobody hears that any more
    s.user.click(MIDDLE + 233 - 25, 28)  # x
    assert lab.until(lambda: not lab.bubbles(), 2), "it did not close"


@case
def the_next_server_takes_an_old_answer_away(s):
    s.hands.call("click", text="Save")
    end(s, ANSWER)
    up(s)
    s.hands.close()
    time.sleep(0.5)
    old = lab.bubbles()
    assert old, "it has gone"
    s.hands = lab.Hands(s.folder)
    s.user = s.hands.user
    s.hands.call("click", text="Save")
    time.sleep(0.5)
    now = lab.bubbles()
    assert len(now) == 1 and now != old, (old, now)


# -- and a reply to it ----------------------------------------------------------------

def waiter(session="lab"):
    p = subprocess.Popen([sys.executable, os.path.join(lab.REPO,
                                                       "qh_reply.py")],
                         stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True)
    p.stdin.write(json.dumps({"session_id": session}))
    p.stdin.close()
    return p


@case
def a_reply_wakes_the_chat(s):
    s.hands.call("click", text="Save")
    p = waiter()
    end(s, ANSWER)
    up(s)
    lab.until(lambda: s.heard("tall")[-1] > 160, 2)  # the line to write
    time.sleep(0.3)
    lab.shot(s.folder + "/reply.png")
    s.user.twice("ctrl")
    lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 2)
    s.user.type("and april?", 0.02)
    time.sleep(0.1)
    lab.shot(s.folder + "/replying.png")
    s.user.key("enter")
    start = time.monotonic()
    same(p.wait(3), 2, "exit code")
    same(p.stderr.read(), "The user replied on the screen: “and april?”.",
         "what the AI is told")
    same(len(s.a.events("press")), 1, "clicks")  # the hands' own
    same(s.a.holds().get("name", ""), "", "the form")
    took = time.monotonic() - start
    time.sleep(0.4)
    lab.shot(s.folder + "/thinks.png")  # the AI does, until it acts
    return "%.0f ms after Enter" % (1000 * took)


@case
def a_reply_to_a_short_answer(s):
    s.hands.call("click", text="Save")
    p = waiter()
    end(s, "Saved.")
    time.sleep(1.5)
    lab.shot(s.folder + "/offered.png")
    same(s.heard("tall"), [], "a card")
    s.user.twice("ctrl")
    assert lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 2), \
        "no keyboard"
    s.user.type("and april?", 0.02)
    time.sleep(5)  # it does not go while they write
    lab.shot(s.folder + "/writing.png")
    s.user.key("enter")
    same(p.wait(3), 2, "exit code")
    same(p.stderr.read(), "The user replied on the screen: “and april?”.",
         "what the AI is told")


@case
def a_reply_after_a_proven_finish(s):
    """That ends the turn without the hook for its end."""
    s.plan(("type_text", {"field": "Name", "text": "Ana"}),
           ("click", {"text": "Next"}), finish={
               "when": "Line 1 of page 2", "say": ANSWER})
    said, wrong, _ = s.told(8)
    assert "TASK DONE" in said, said
    p = waiter()
    said, _, _ = s.hands.call("hook", event="after", session="lab")
    same(json.loads(said)["continue"], False, "the hook")
    lab.until(lambda: s.heard("tall") and s.heard("tall")[-1] > 160, 3)
    s.user.twice("ctrl")
    lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 2)
    s.user.type("thanks", 0.02)
    s.user.key("enter")
    same(p.wait(3), 2, "exit code")


@case
def the_mouse_after_the_end(s):
    """The task is over: a movement stops nothing, and the next one runs."""
    s.hands.call("click", text="Save")
    end(s, "Saved.")
    for i in range(6):
        s.user.move(400 + 60 * (i % 2), 420, 0.2)
        time.sleep(0.15)
    s.user.key("esc")
    s.user.key("esc")
    said, wrong, _ = s.hands.call("click", text="Save")
    assert not wrong, said
    same(s.a.holds()["saved"], 2, "saved")


@case
def nobody_replies(s):
    """The waiting process ends when the card is closed, or when the user
    writes in the chat."""
    s.hands.call("click", text="Save")
    p = waiter()
    end(s, ANSWER)
    up(s)
    time.sleep(0.6)
    s.user.click(MIDDLE + 233 - 25, 28)  # x
    same(p.wait(3), 0, "exit code")
    s.hands.call("click", text="Save")
    p = waiter()
    end(s, ANSWER)
    time.sleep(1.0)
    s.hands.call("hook", event="request", prompt="something else")
    same(p.wait(3), 0, "exit code")
    p = waiter()
    end(s, ANSWER)  # the hands have done nothing for this one
    same(p.wait(4), 0, "exit code")


@case
def told_and_then_the_turn_ends(s):
    """What was not read yet makes the AI go on."""
    s.hands.call("click", text="Save")
    tell(s, "and april?")
    s.user.key("enter")
    time.sleep(0.3)
    said, _, _ = end(s, ANSWER)
    same(json.loads(said), {"decision": "block", "reason": "The user wrote to "
                            "you on the screen: “and april?”."}, "the hook")


# -- the keyboard ------------------------------------------------------------------------

@case
def a_click_elsewhere_gives_the_keyboard_back(s):
    ask(s)
    s.user.twice("ctrl")
    lab.until(lambda: s.heard("typing") and s.heard("typing")[-1], 2)
    s.user.click(420, 177, 0.3)  # Name
    assert lab.until(lambda: not s.heard("typing")[-1], 2), "it kept it"
    s.user.type("abc", 0.03)
    lab.until(lambda: s.a.holds().get("name") == "abc", 1)
    same(s.a.holds().get("name"), "abc", "typed into the window")
    s.user.click(*row(2))
    same(s.told(3)[0], "The user chose: “The first one”.", "answer")


@case
def remarks(s):
    """They stand in the banner for a while; the steps go on."""
    s.number = s.hands.start("run_actions", say="Now the address.", actions=[
        {"tool": "type_text", "args": {"field": "Name", "text": "Ana"}},
        {"tool": "wait", "args": {"ms": 900}},
        {"tool": "click", "args": {"text": "Save"}, "say": "Saving it. The "
         "city is still missing, but the form accepts that, so I leave it."},
        {"tool": "wait", "args": {"ms": 900}}])
    time.sleep(1.0)
    lab.shot(s.folder + "/one.png", (500, 0, 600, 80))
    lab.until(lambda: s.a.holds()["saved"], 5)
    time.sleep(0.5)
    lab.shot(s.folder + "/two.png", (500, 0, 600, 80))
    said, wrong, _ = s.told(8)
    assert not wrong, said


if __name__ == "__main__":
    pause.CASES[:] = CASES
    sys.exit(pause.main(__file__))
