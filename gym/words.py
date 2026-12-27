#!/usr/bin/env python3
"""What the user says, in the bubble (qh_words.py): the voice as it is, but
with a talk key and ears that belong to the test, on the hidden desktop.

    python3 gym/words.py [NAME ...]      prints one line per case
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lab  # noqa: E402
import pause  # noqa: E402
import talk  # noqa: E402
from pause import same  # noqa: E402

CASES = []
TOP = (500, 0, 600, 330)


def case(func):
    func.hands = {"env": {"LAB_VOICE": "1"}}
    CASES.append(func)
    return func


def sent(s):
    """What the chat would have got."""
    return [part.split("\nqwen-hands: ")[0].strip() for part in
            s.log().split("to the chat: ")[1:]]


def look(s, name, box=TOP):
    lab.shot("%s/%s.png" % (s.folder, name), box)


@case
def the_words_as_they_come(s):
    s.user.tell("talk 1")
    assert lab.until(lab.bubbles, 3), "no bubble"
    time.sleep(0.8)
    look(s, "1-listening")
    for n, text in enumerate((
            "Turn on", "Turn on the dark theme",
            "Turn on the dark theme and then open the <b>settings</b> & "
            "change the language to Portuguese")):
        s.user.tell("ears " + json.dumps({"is": "text", "text": text,
                                          "sure": max(0, len(text) - 12)}))
        time.sleep(0.3)
        look(s, "2-words-%d" % n)
    s.user.tell("talk 0")
    s.user.tell("ears " + json.dumps({
        "is": "final", "text": text, "words": [], "began": 0.0}))
    time.sleep(0.4)
    look(s, "3-heard")
    assert lab.until(lambda: sent(s), 3), "nothing for the chat"
    assert sent(s)[0].startswith(text), sent(s)
    time.sleep(6.5)
    look(s, "4-thinking")
    s.hands.call("click", text="Save")
    time.sleep(0.2)
    look(s, "5-acting")
    s.user.tell("chat " + json.dumps({"result": "The dark theme is on, and "
                                      "the language is Portuguese now."}))
    time.sleep(1.0)
    look(s, "6-done")
    assert lab.until(lambda: not lab.bubbles(), 9), "it stays"


@case
def an_answer_to_a_question(s):
    """The words stand in the card, and the one who asked gets them: not the
    chat, which reads nothing before that call has its answer."""
    talk.ask(s, question="Which invoice?", choices=["The later one", "Both"])
    s.user.talk("the", "the later one", "Open", "Open Mail please", final=False)
    look(s, "1-while-they-speak")
    s.user.tell("ears " + json.dumps({"is": "final", "text": "Open Mail "
                                      "please", "words": [], "began": 0.0}))
    said, wrong, _ = s.told(3)
    same((said, wrong), ("The user answered in their own words: “Open Mail "
                         "please”.", False), "answer")
    time.sleep(0.3)
    look(s, "2-after")
    same(sent(s), [], "to the chat")
    same(lab.focused(), "Orders", "it was no step of its own")
    talk.untouched(s)


@case
def words_over_an_old_answer(s):
    s.hands.call("click", text="Save")
    s.user.tell("chat " + json.dumps({"result": "It is done.\n" * 12}))
    talk.up(s)
    look(s, "1-answer")
    s.user.talk("And", "And now the other one", final=False)
    look(s, "2-speaking")
    s.user.tell("ears " + json.dumps({"is": "final", "words": [], "began": 0.0,
                                      "text": "And now the other one"}))
    time.sleep(0.5)
    look(s, "3-heard")
    assert lab.until(lambda: sent(s), 3), "nothing for the chat"
    assert sent(s)[0].startswith("And now the other one"), sent(s)
    s.user.tell("chat " + json.dumps({"result": ""}))
    assert lab.until(lambda: not lab.bubbles(), 9), "it stays"


@case
def called_off(s):
    s.user.tell("talk 1")
    assert lab.until(lab.bubbles, 3), "no bubble"
    time.sleep(0.6)
    s.user.tell("talk 0")
    s.user.tell("ears " + json.dumps({"is": "final", "text": "", "words": [],
                                      "began": 0.0}))
    assert lab.until(lambda: not lab.bubbles(), 1.5), "it stays"
    same(sent(s), [], "to the chat")


@case
def without_the_ai(s):
    """What needs no AI is done at once, and the banner shows the step."""
    s.user.talk("Click", "Click save")
    assert lab.until(lambda: s.a.holds().get("saved") == 1, 4), "not clicked"
    look(s, "1-done")
    time.sleep(0.8)
    look(s, "2-over")
    assert lab.until(lambda: not lab.bubbles(), 6), "it stays"
    same(sent(s), [], "to the chat")


@case
def while_the_ai_works(s):
    """The words stand over its steps, it goes on, and the end of its turn does
    not take the bubble away from somebody who speaks."""
    s.plan(("click", {"text": "Save"}), ("wait", {"ms": 1500}),
           ("click", {"text": "Next"}))
    assert lab.until(lambda: s.a.holds().get("saved") == 1, 4), "not clicked"
    s.user.tell("talk 1")
    time.sleep(0.5)
    s.user.tell("ears " + json.dumps({"is": "text", "sure": 4,
                                      "text": "and make it"}))
    time.sleep(0.3)
    look(s, "1-over-its-steps")
    said, wrong, _ = s.told()
    assert not wrong, said
    s.user.tell("chat " + json.dumps({"result": "Done."}))
    time.sleep(1.5)
    look(s, "2-its-turn-is-over")
    assert lab.bubbles(), "it went"
    s.user.tell("talk 0")
    s.user.tell("ears " + json.dumps({"is": "final", "text": "", "words": [],
                                      "began": 0.0}))
    time.sleep(0.5)
    look(s, "3-nothing-was-said")
    assert lab.until(lambda: not lab.bubbles(), 5), "it stays"


@case
def something_is_wrong(s):
    s.user.tell("talk 1")
    time.sleep(0.5)
    s.user.tell("ears " + json.dumps({"is": "error", "text": "no microphone "
                                      "was found: is one plugged in, and does "
                                      "the desktop let programs use it?"}))
    time.sleep(0.7)
    look(s, "1-why")
    time.sleep(3)
    assert lab.bubbles(), "too short to read"
    assert lab.until(lambda: not lab.bubbles(), 6), "it stays"


if __name__ == "__main__":
    pause.CASES[:] = CASES
    sys.exit(pause.main(__file__))
