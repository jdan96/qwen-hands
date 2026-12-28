#!/usr/bin/env python3
"""What happens when the user takes the mouse, on the hidden desktop with real
windows and a simulated user (lab.py). Every case runs in one desktop:

    python3 gym/pause.py [NAME ...]      prints one line per case

test_pause.py runs it too. Each case ends with what the windows got: nothing
twice, nothing missing, nothing in a window it was not meant for."""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lab  # noqa: E402

CASES = []
LONG = "The quick brown fox jumps over the lazy dog. " * 6


def case(func):
    CASES.append(func)
    return func


class Scene:
    """Two windows side by side, the server, and the user."""

    def __init__(self, folder, kinds=("form", "list"), **hands):
        self.folder = folder
        self.a = lab.Window("Orders", (60, 120, 700, 560), folder, kinds[0])
        self.b = lab.Window("Mail", (820, 120, 700, 560), folder, kinds[1]) \
            if kinds[1] else None
        self.hands = lab.Hands(folder, **hands)
        self.user = self.hands.user
        lab.sway('[title="^Orders$"] focus')
        lab.until(lambda: lab.focused() == "Orders")
        self.began = time.monotonic()

    def close(self):
        self.hands.close()
        for w in (self.a, self.b):
            if w and w.it.poll() is None:
                w.close()
        for pid in lab.bubbles():  # not on top of the next case's
            os.kill(pid, 15)

    def plan(self, *steps, **more):
        self.number = self.hands.start("run_actions", actions=[
            {"tool": t, "args": a} for t, a in steps], **more)
        return self.number

    def told(self, seconds=30.0):
        return self.hands.told(self.number, seconds)

    def keys(self):
        return [w for _, w in self.hands.sent(self.began)
                if w[0] == "k" and w.endswith(" 1")]

    def typing(self, more=12):
        """Wait until the hands are in the middle of a text."""
        assert lab.until(lambda: len(self.keys()) > more, 8), "no typing"

    def log(self):
        with open(self.hands.log) as f:
            return f.read()

    def quiet(self, since, seconds=0.6):
        """Nothing is sent by the hands for so long."""
        time.sleep(seconds)
        sent = self.hands.sent(since)
        assert not sent, "sent while the user had the mouse: %r" % sent[:5]


def same(got, wanted, what=""):
    assert got == wanted, "%s: %r, not %r" % (what, got, wanted)


def mail_untouched(s):
    got = s.b.events("press", "key", "wheel")
    assert not got, "the other window got %r" % got[:5]


# -- only moved: it goes on by itself ----------------------------------------

@case
def moved_while_typing_into_a_field(s):
    text = LONG.strip()
    s.plan(("type_text", {"field": "Name", "text": text}),
           ("type_text", {"field": "City", "text": "Leon"}),
           ("click", {"text": "Save"}))
    s.typing()
    s.user.move(420, 500, 0.4)
    rest = time.monotonic()
    s.quiet(rest)
    said, wrong, _ = s.told()
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["city"], s.a.holds()["saved"]),
         (text, "Leon", 1), "the form")
    mail_untouched(s)
    return "went on %.2f s after the last movement" % (
        min(t for t, _ in s.hands.sent(rest)) - rest)


@case
def moved_over_the_other_window(s):
    """With "focus follows mouse", as sway has it, the other window gets the
    keyboard: it must not get the text."""
    s.plan(("click", {"text": "Name"}), ("type_text", {"text": LONG}))
    s.typing()
    s.user.move(1100, 400, 0.3)
    lab.until(lambda: lab.focused() == "Mail", 1)
    same(lab.focused(), "Mail", "in front meanwhile")
    said, wrong, _ = s.told()
    assert not wrong, said
    same(s.a.holds()["name"], LONG, "the field")
    mail_untouched(s)


@case
def moved_during_many_clicks(s):
    """Each place is clicked once, and none is left out."""
    x, y = 655, 636  # Save, on the screen
    s.hands.call("look")
    points = [[x * 0.8, y * 0.8]] * 14
    s.number = s.hands.start("click", points=points, look_after=False)
    lab.until(lambda: s.a.holds().get("saved", 0) >= 4)
    s.user.move(300, 300, 0.4)
    mid = s.a.holds()["saved"]
    said, wrong, _ = s.told()
    assert not wrong, said
    assert mid < 14, "too late to test anything"
    lab.until(lambda: s.a.holds()["saved"] == 14, 1)
    same(s.a.holds()["saved"], 14, "clicks")


@case
def moved_while_a_menu_is_open(s):
    s.plan(("click", {"text": "View"}), ("wait", {"ms": 900}),
           ("click", {"text": "Zoom out"}))
    lab.until(lambda: s.a.events("menu"))
    time.sleep(0.2)
    s.user.move(400, 420, 0.4)
    time.sleep(0.5)
    lab.shot(s.folder + "/menu.png")
    opened = s.a.events("menu")
    same([m["open"] for m in opened], [1], "the menu while paused")
    said, wrong, _ = s.told()
    assert not wrong, said
    same(s.a.holds()["picked"], ["Zoom out"], "picked")


@case
def several_pauses(s):
    text = LONG * 2
    s.plan(("type_text", {"field": "Name", "text": text}),
           ("type_text", {"field": "City", "text": "Leon"}),
           ("click", {"text": "Save"}))
    for i, spot in enumerate(((400, 500), (500, 420), (300, 600))):
        s.typing(12 + 15 * i)
        s.user.move(*spot, 0.3)
        at = len(s.keys())
        lab.until(lambda: len(s.keys()) > at, 9)
    said, wrong, _ = s.told(40)
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), (text, 1), "the form")
    same(s.log().count("paused:"), 3, "pauses")
    mail_untouched(s)


@case
def a_nudge_is_no_pause(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("click", {"text": "Save"}))
    s.typing()
    for _ in range(4):
        s.user.nudge(8)
        time.sleep(0.01)
    said, wrong, _ = s.told()
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), (LONG, 1), "the form")
    same(s.log().count("paused:"), 0, "pauses")


def written_again(s, *steps):
    """What was meant for City went into Name, and the hands write both once
    more, when the user takes the mouse."""
    def name():
        return s.a.holds().get("name", "")
    s.plan(*steps)
    assert lab.until(lambda: name() == "Leon", 8), "the click got through"
    assert lab.until(lambda: 9 < len(name()) < 200, 8), "not written again"
    s.user.move(420, 500, 0.3)
    said, wrong, _ = s.told()
    assert not wrong, said
    same(len(s.a.events("deaf")), 1, "clicks that nobody got")
    same((name(), s.a.holds().get("city"), s.a.holds()["saved"]),
         (LONG.strip(), "Leon", int(steps[-1][0] == "click")), "the form")


TWO_FIELDS = (("type_text", {"field": "Name", "text": LONG.strip()}),
              ("type_text", {"field": "City", "text": "Leon"}))
SAVE = "click", {"text": "Save"}


@case
def moved_while_two_fields_are_written_again(s):
    written_again(s, *TWO_FIELDS, SAVE)


@case
def moved_while_the_last_field_is_written_again(s):
    """The plan is over then, and only its picture is missing."""
    written_again(s, *TWO_FIELDS)


@case
def moved_while_a_form_is_written_again(s):
    """The same for `fill`: it looks at all that it has set, also at what it
    had set before the pause."""
    written_again(s, ("fill", {"values": {"Name": LONG.strip(),
                                          "City": "Leon"}}), SAVE)


for _case in CASES[-3:]:
    _case.kinds = "deaf", "list"


def cut_a_drag(s, x1, y1, x2, y2):
    s.hands.call("type_text", field="Name", text="one two three four five")
    s.hands.call("look")
    began = time.monotonic()

    def sent():
        return [w for _, w in s.hands.sent(began)
                if w in ("b 272 1", "b 272 0", "k 1 1")]
    s.number = s.hands.start("drag", x1=x1, y1=y1, x2=x2, y2=y2)
    lab.until(sent, 3)
    s.user.move(300, 420, 0.3)
    return s.told() + (sent(),)


@case
def a_drag_is_called_off_and_done_again(s):
    said, wrong, _, sent = cut_a_drag(s, 400, 330, 520, 340)
    assert not wrong, said
    same(sent, ["b 272 1", "k 1 1", "b 272 0", "b 272 1", "b 272 0"], "sent")


@case
def a_drag_that_left_something(s):
    """It had marked half a line already: the AI decides."""
    said, wrong, pictures, sent = cut_a_drag(s, 150, 177, 420, 177)
    assert wrong and "called off" in said, said
    same(pictures, 1, "pictures")
    same(sent, ["b 272 1", "k 1 1", "b 272 0"], "sent")


for _func in (a_drag_is_called_off_and_done_again, a_drag_that_left_something):
    _func.hands = {"env": {"QWEN_HANDS_SPEED": "slow"}}


# -- the user does something in the hands' window -----------------------------

@case
def clicked_and_the_page_changed(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("type_text", {"field": "City", "text": "Leon"}),
           ("click", {"text": "Save"}))
    s.typing()
    s.user.click(310, 636, 0.3)  # Next
    lab.until(lambda: s.a.holds()["page"] == 2)
    rest = time.monotonic()
    said, wrong, pictures = s.told()
    assert wrong and "they clicked" in said and "changed" in said, said
    assert "do(fix={})" in said and "TASK" not in said, said
    same(pictures, 1, "pictures")
    took = s.hands.answers[s.number][0] - rest
    assert not s.hands.sent(rest), s.hands.sent(rest)[:5]
    same(s.a.holds()["saved"], 0, "saved")
    mail_untouched(s)
    return "told the AI %.1f s after the click" % took


@case
def clicked_but_nothing_changed(s):
    """A click on an empty spot: names still find their target."""
    s.plan(("wait", {"ms": 700}),
           ("type_text", {"field": "City", "text": "Leon"}),
           ("click", {"text": "Save"}))
    time.sleep(0.3)
    s.user.click(600, 330, 0.3)
    said, wrong, _ = s.told()
    assert not wrong, said
    same((s.a.holds()["city"], s.a.holds()["saved"]), ("Leon", 1), "the form")


@case
def clicked_into_another_field_before_blind_typing(s):
    """Text without a field would go where the user has put the cursor."""
    s.plan(("click", {"field": "Name"}), ("wait", {"ms": 900}),
           ("type_text", {"text": "Ana"}))
    assert lab.until(lambda: s.a.events("press"), 8), "no click"
    s.user.move(700, 500, 0.2)
    time.sleep(0.1)
    s.user.click(420, 262, 0.3)  # City
    said, wrong, _ = s.told()
    assert wrong and "keyboard" in said, said
    same((s.a.holds().get("name", ""), s.a.holds().get("city", "")), ("", ""),
         "the form")


@case
def clicked_into_another_field(s):
    """The same words are there: each step finds its own field."""
    s.plan(("click", {"field": "Name"}), ("wait", {"ms": 900}),
           ("type_text", {"field": "Name", "text": "Ana"}),
           ("click", {"text": "Save"}))
    assert lab.until(lambda: s.a.events("press"), 8), "no click"
    s.user.move(700, 500, 0.2)
    time.sleep(0.1)
    s.user.click(420, 262, 0.3)  # City
    said, wrong, _ = s.told()
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds().get("city", ""),
          s.a.holds()["saved"]), ("Ana", "", 1), "the form")


# -- the user goes to a window of their own ------------------------------------

def leave(s):
    """The user goes to the other window and writes there."""
    s.typing()
    s.user.click(1150, 636, 0.3)  # below its text: nothing happens there
    lab.until(lambda: lab.focused() == "Mail")
    s.user.type("hello", 0.02)


def only_hello(s):
    got = "".join(e["text"] for e in s.b.events("key"))
    same(got, "hello", "typed in the other window")
    same(len(s.b.events("press")), 1, "clicks in the other window")


@case
def left_and_says_go_on(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("type_text", {"field": "City", "text": "Leon"}),
           ("click", {"text": "Save"}))
    leave(s)
    rest = time.monotonic()
    s.quiet(rest, 4)  # as long as they are there it waits
    same(lab.focused(), "Mail", "in front")
    assert s.number not in s.hands.answers, "it did not wait"
    s.user.twice("ctrl")
    said, wrong, _ = s.told()
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["city"], s.a.holds()["saved"]),
         (LONG, "Leon", 1), "the form")
    only_hello(s)


@case
def left_and_comes_back(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("type_text", {"field": "City", "text": "Leon"}),
           ("click", {"text": "Save"}))
    leave(s)
    time.sleep(0.5)
    s.user.click(600, 330, 0.3)
    rest = time.monotonic()
    said, wrong, _ = s.told()
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["city"], s.a.holds()["saved"]),
         (LONG, "Leon", 1), "the form")
    only_hello(s)
    return "went on %.2f s after they came back" % (
        min(t for t, _ in s.hands.sent(rest)) - rest)


@case
def left_during_blind_typing(s):
    """The rest of a text without a field is not typed by guess."""
    s.plan(("click", {"field": "Name"}), ("type_text", {"text": LONG}),
           ("click", {"text": "Save"}))
    s.typing()
    s.user.click(1150, 636, 0.3)
    s.user.type("hello", 0.02)
    s.user.twice("ctrl")
    said, wrong, pictures = s.told()
    n = len(s.a.holds()["name"])
    same(s.a.holds()["name"], LONG[:n], "what was typed")
    assert wrong and "first %d of its characters" % n in said, said
    only_hello(s)
    # the AI has seen it and goes on: what is left, no more
    said, wrong, _ = s.hands.call("do", fix={})
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["saved"]), (LONG, 1), "the form")
    only_hello(s)


def allowed(s, how):
    """An AI app that asks before each call: its window is Mail here."""
    said, wrong, _ = s.hands.call("click", text="Next")
    assert not wrong, said
    s.user.move(1100, 420, 0.3)
    lab.sway('[title="^Mail$"] focus')  # not every desktop does that by itself
    how()
    start = time.monotonic()
    s.plan(("click", {"text": "Next"}))
    said, wrong, _ = s.told(4)
    assert not wrong, said
    same(s.a.holds()["page"], 3, "page")
    return "%.2f s after it" % (time.monotonic() - start)


@case
def allowed_by_a_click_in_the_chat(s):
    return allowed(s, s.user.click)


@case
def allowed_by_a_key_in_the_chat(s):
    return allowed(s, lambda: s.user.key("1"))


@case
def writing_in_the_chat_is_no_yes(s):
    """They write to the AI while it thinks: its next call must not take the
    keyboard away from them. Enter sends it, and lets it go on."""
    s.hands.call("click", text="Next")
    s.user.click(1100, 420)
    s.user.type("and after that")
    s.plan(("click", {"text": "Next"}))
    time.sleep(2.2)
    same(s.a.holds()["page"], 2, "page meanwhile")
    same(lab.focused(), "Mail", "in front")
    s.user.type(" save it")
    s.user.key("enter")
    said, wrong, _ = s.told(4)
    assert wrong and "written to you in the chat" in said, said
    said, wrong, _ = s.hands.call("click", text="Next")
    assert not wrong, said
    same(s.a.holds()["page"], 3, "page in the end")


for _case in CASES[-3:]:
    _case.hands = {"env": {"LAB_CHAT": "Mail"}}


@case
def closed_the_window(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("click", {"text": "Save"}))
    leave(s)
    s.a.close()
    s.user.twice("ctrl")
    said, wrong, _ = s.told()
    assert wrong and "closed" in said, said
    only_hello(s)


@case
def never_comes_back(s):
    """The call ends in time, says so, and the plan goes on with the next."""
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("type_text", {"field": "City", "text": "Leon"}),
           ("click", {"text": "Save"}))
    leave(s)
    said, wrong, pictures = s.told()
    took = s.hands.answers[s.number][0] - s.began
    assert wrong and "PAUSED" in said and "do(fix={})" in said, said
    same(pictures, 0, "pictures of the user's window")
    rest = time.monotonic()
    again = s.hands.start("do", fix={})
    s.quiet(rest, 1.0)
    s.user.twice("ctrl")
    said, wrong, _ = s.hands.told(again)
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["city"], s.a.holds()["saved"]),
         (LONG, "Leon", 1), "the form")
    only_hello(s)
    return "came back after %.1f s" % took


never_comes_back.hands = {"env": {"LAB_PATIENCE": "6"}}


@case
def typed_there_and_never_says_go_on(s):
    """The AI gets a picture with what they typed, and still has to wait."""
    s.hands.call("click", text="Name", look_after=False)
    s.plan(*[("click", {"text": "Next"})] * 3, ("click", {"text": "Save"}))
    lab.until(lambda: s.a.holds().get("page") == 2)
    s.user.click(500, 600)  # the large field below
    s.user.type("mine")
    page = s.a.holds()["page"]
    said, wrong, pictures = s.told()
    assert wrong and "PAUSED" in said and "do(fix={})" in said, said
    same(pictures, 1, "pictures")
    rest = time.monotonic()
    again = s.hands.start("do", fix={})
    s.quiet(rest, 2.5)
    s.user.twice("ctrl")
    said, wrong, _ = s.hands.told(again)
    same(s.a.holds()["page"], 4 if not wrong else page, "page")
    return said.split("\n")[0][:150]


typed_there_and_never_says_go_on.hands = {"env": {"LAB_PATIENCE": "4"}}


@case
def a_look_does_not_show_their_window(s):
    s.hands.call("move", x=100, y=100, look_after=False)
    s.user.click(1150, 636, 0.3)
    s.user.type("hello", 0.02)
    s.number = s.hands.start("look")
    time.sleep(1.0)
    assert s.number not in s.hands.answers, "it did not wait"
    s.user.twice("ctrl")
    said, wrong, pictures = s.told()
    same((wrong, pictures), (False, 1), "the look")


# -- and the real stop ------------------------------------------------------

@case
def stopped_during_a_pause(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("click", {"text": "Save"}))
    s.typing()
    s.user.move(420, 500, 0.3)
    time.sleep(0.3)
    s.user.twice("esc")
    rest = time.monotonic()
    said, wrong, _ = s.told(3)
    assert "The user took over" in said, said
    s.quiet(rest, 2.5)
    said, wrong, _ = s.hands.call("click", text="Save")
    assert wrong and "The user took over" in said, said
    same(s.a.holds()["saved"], 0, "saved")


@case
def stopped_while_acting(s):
    s.plan(("type_text", {"field": "Name", "text": LONG}),
           ("click", {"text": "Save"}))
    s.typing()
    s.user.twice("esc")
    said, wrong, _ = s.told(3)
    assert "The user took over" in said, said
    same(s.a.holds()["saved"], 0, "saved")


@case
def took_over_a_hidden_desktop(s):
    """Esc twice in the window of a hidden desktop is for the AI in there.
    This one waits, and goes on when they are back in its window."""
    other = lab.Hidden(s.folder, (820, 480, 700, 480))
    try:
        lab.sway('[title="^Orders$"] focus')
        s.plan(("type_text", {"field": "Name", "text": LONG}),
               ("click", {"text": "Save"}))
        s.typing()
        s.user.click(1170, 900, 0.3)
        assert lab.until(lambda: other.window()[1]), "it has no focus"
        s.user.twice("esc")
        time.sleep(0.4)
        said, wrong, _ = other.call("press", keys="F5")
        assert wrong and "took over" in said, said
        s.user.key("a")
        s.user.twice("esc")  # for the program in there
        lab.until(lambda: len(other.keys()) == 3, 2)
        same(other.keys(), [0x41, 0x1000000, 0x1000000], "keys in there")
        rest = time.monotonic()
        s.quiet(rest, 1.5)
        assert "stopped" not in s.log(), s.log()[-400:]
        s.user.click(600, 330, 0.3)
        said, wrong, _ = s.told(9)
        assert not wrong, said
        same((s.a.holds()["name"], s.a.holds()["saved"]), (LONG, 1), "the form")
        s.user.click(1170, 900, 0.3)
        s.user.key("rctrl")
        assert lab.until(lambda: "given them back" in other.call("look")[0],
                         3), "the other AI has not got it back"
    finally:
        other.close()


# -- programs and replays -----------------------------------------------------

@case
def in_a_program(s):
    s.number = s.hands.start("run_code", timeout_s=4, look_after=False, code=(
        "for i in range(12):\n"
        "    api.click(points=[[655, 636]])\n"
        "    api.wait(ms=60)\n"
        "print('done')\n"))
    lab.until(lambda: s.a.holds().get("saved", 0) >= 3, 8)
    s.user.move(400, 420, 0.3)
    time.sleep(1.0)
    s.user.move(300, 400, 0.3)
    said, wrong, _ = s.told()
    assert not wrong and "done" in said, said
    same(s.a.holds()["saved"], 12, "clicks")


@case
def in_a_replay(s):
    s.hands.call("run_actions", actions=[
        {"tool": "type_text", "args": {"field": "Name", "text": LONG}},
        {"tool": "type_text", "args": {"field": "City", "text": "Leon"}},
        {"tool": "click", "args": {"text": "Save"}}])
    said, wrong, _ = s.hands.call("replay", save="lab", last=3)
    assert not wrong, said
    s.began = time.monotonic()
    s.number = s.hands.start("replay", name="lab")
    s.typing()
    s.user.move(400, 420, 0.3)
    said, wrong, _ = s.told()
    assert not wrong, said
    same((s.a.holds()["name"], s.a.holds()["city"], s.a.holds()["saved"]),
         (LONG, "Leon", 2), "the form")


def run(names, folder):
    bad = 0
    for func in CASES:
        name = func.__name__
        if names and not any(re.search(n, name) for n in names):
            continue
        place = os.path.join(folder, name)
        shutil.rmtree(place, ignore_errors=True)
        os.makedirs(place)
        start, scene, more = time.monotonic(), None, ""
        try:
            scene = Scene(place, getattr(func, "kinds", ("form", "list")), **{
                "env": {}, **getattr(func, "hands", {})})
            more = func(scene) or ""
            result = "ok"
        except Exception as e:
            bad += 1
            result = "FAILED %s: %s" % (type(e).__name__, e)
            more = "".join(traceback.format_exc().splitlines(True)[-4:-1])
            try:
                lab.shot(place + "/failed.png")
                more += "\n" + scene.log()[-1500:]
            except Exception:
                pass
        finally:
            if scene:
                scene.close()
        print(json.dumps({"case": name, "result": result, "more": more,
                          "seconds": round(time.monotonic() - start, 1)}),
              flush=True)
    return bad


def main(path):
    """In the hidden desktop: runs the cases. Outside: starts it."""
    if os.environ.get("LAB_IN"):
        return min(1, run(sys.argv[1:], os.environ["LAB_IN"]))
    folder = os.environ.get("LAB_OUT") or tempfile.mkdtemp("-qwen-hands-lab")
    os.makedirs(folder, exist_ok=True)
    return lab.main(["env", "LAB_IN=" + os.path.abspath(folder),
                     "QWEN_HANDS_SOUND=0", sys.executable,
                     os.path.abspath(path)] + sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main(__file__))
