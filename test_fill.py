"""fill (qh_fill): a whole form in one step. The rules first, then whole forms
of different builds on the pretend desktop: real windows, read as pictures."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import numpy as np

import qh_fill
import qh_moves
import qh_page
import qh_target
import qh_text
from test_page import Sheet

HERE = os.path.dirname(os.path.abspath(__file__))
GYM = os.path.join(HERE, "gym")


class RuleTests(unittest.TestCase):
    def test_an_option_that_is_not_seen_chosen_is_told(self):
        Control, unseen = qh_page.Control, qh_fill.Filler.unseen
        entry = qh_fill.Entry("Call", "Evening")
        c = Control("tick", "Evening", (0, 0, 14, 14), on=True)
        self.assertIsNone(unseen(entry, c, c))
        for now in (None, c._replace(on=None)):
            self.assertIn("does not show it", unseen(entry, c, now))
        row = c._replace(label="Morning | Afternoon | Evening")
        self.assertIn("taken for %r" % row.label, unseen(entry, row, row))
        self.assertIsNone(unseen(qh_fill.Entry("Call", "Morning"), *[
            c._replace(label="Morning - 8 to 12")] * 2))
        some = Control("list", "Day", (0, 0, 90, 24), holds="Monday")
        entry = qh_fill.Entry("Day", "Monday")
        self.assertIsNone(unseen(entry, some, some))
        self.assertIn("does not show it", unseen(
            entry, some, some._replace(holds="")))

    def test_a_guess_is_forgotten_when_it_is_clear_which_one(self):
        def left(values, done, fixed):
            entries = qh_fill.entries_of(values)
            for e in entries:
                e.done = e.key in done
            qh_fill.forget_guesses(entries, fixed)
            return [e.key for e in entries if not e.done]
        values = {"Amount": "1200", "Injured": False, "Texts": False,
                  "Cost": 1200, "Hurt?": "No"}
        right = {"Cost", "Hurt?"}
        self.assertEqual(left(values, right | {"Texts"}, right), [])
        self.assertEqual(left(values, right, right), ["Injured", "Texts"])
        self.assertEqual(left(values, right, ()),
                         ["Amount", "Injured", "Texts"])
        self.assertEqual(left(values, {"Texts"}, right),
                         ["Amount", "Injured", "Cost", "Hurt?"])
        self.assertEqual(left({"Fee": 5, "Cost": 1200}, {"Cost"}, {"Cost"}),
                         ["Fee"])

    def test_which_label_is_meant(self):
        for wanted, label, least, most in (
                ("Name", "Name", 5, 5), ("Name", "Name *", 4, 5),
                ("E-mail", "E-mail address", 3, 4), ("Name", "Full name", 2, 2),
                ("Passenger name", "Name", 2, 2),
                ("Language", "Languages", 4, 5),
                ("agree to the terms", "1agree to the terms", 4, 4),
                ("To", "Go to page", 0, 0), ("From", "To", 0, 0),
                ("Light", "Right", 0, 0), ("Adults", "Children", 0, 0),
                ("11", "1", 0, 0), ("1", "11", 0, 0), ("11", "11", 5, 5),
                ("5 GHz", "2.4 GHz", 0, 0), ("1 month", "11 months", 0, 0),
                ("2 months", "3 months", 0, 0), ("4", "4 hours", 3, 5),
                ("Type of damage", "Kind of damage", 0, 0),
                ("Password of the guests", "Password for guests", 4, 4),
                ("Password for guests", "Password", 2, 2)):
            got = qh_fill.score(wanted, label)
            self.assertTrue(least <= got <= most, (wanted, label, got))

    def test_a_wide_button_with_a_short_name_is_not_greyed_out(self):
        import numpy as np
        view = qh_fill.View.__new__(qh_fill.View)
        view.full = np.full((400, 700, 3), 32, np.uint8)
        view.frame = 0, 0, 700, 400
        boxes = [(20, 20 + 40 * n, 60, 12) for n in range(5)] + [
            (330, 314, 30, 10), (330, 354, 30, 10)]
        view.pieces = [types.SimpleNamespace(
            x=x, y=y, w=w, h=h, conf=90, text="Next") for x, y, w, h in boxes]
        for n, (x, y, w, h) in enumerate(boxes):  # the last one is grey
            view.full[y:y + h, x:x + w:3] = 75 if n == 6 else 240
        self.assertFalse(view.dim((20, 304, 660, 30)))
        self.assertTrue(view.dim((20, 344, 660, 30)))
        self.assertTrue(view.dim(boxes[6]))

    def test_a_long_list_waits_while_the_user_has_the_mouse(self):
        """Not even the pointer moves then: it is theirs."""
        import qwen_hands
        did = []

        def gate():
            raise qwen_hands.Paused("the user has the mouse")
        filler = qh_fill.Filler.__new__(qh_fill.Filler)
        filler.h, filler.ctx = qwen_hands, {
            "pauser": types.SimpleNamespace(gate=gate),
            "pointer": types.SimpleNamespace(
                move=lambda *a: did.append(a), wheel=did.append)}
        with self.assertRaises(qwen_hands.Paused):
            filler.list_on(types.SimpleNamespace(scale=1), None,
                           ([], (0, 0, 90, 90)), "down", "Lisbon", None)
        self.assertEqual(did, [])

    def test_values(self):
        got = qh_fill.entries_of({
            "Name|Full name": "Ana", "Guests": {"Password": "x"},
            "Languages": ["English", "French"], "Nothing": None})
        self.assertEqual([(e.words, e.value, e.section) for e in got], [
            (["Name", "Full name"], "Ana", None), (["Password"], "x", "Guests"),
            (["Languages"], ["English", "French"], None)])
        for bad in ("x", {"": "x"}, {"Name": []}, {"Name": [{}]}, 3):
            with self.assertRaises(ValueError, msg=repr(bad)):
                qh_fill.entries_of(bad)

    def test_yes_no_and_numbers(self):
        self.assertEqual([qh_fill._flag(v) for v in (
            True, "yes", "No", "off", "Window", 1)],
            [True, True, False, False, None, None])
        self.assertEqual([qh_fill._number(v) for v in (
            3, "3", "4 hours", "0€", "600 222 333", "KT204518", 2.0, True)],
            ["3", "3", "4", "0", None, None, "2", None])

    def test_yes_to_an_option_named_with_its_list(self):
        for words, name, offers, want in (
                ("Dark theme", "Theme", ["Light", "Dark"], ["Dark"]),
                ("Theme: dark", "Theme", ["Light", "Dark"], ["Dark"]),
                ("Purple theme", "Theme", ["Light", "Dark"], []),
                ("Very dark theme", "Theme", ["Light", "Dark"], []),
                ("Dark theme", "Theme", None, ["Dark"]),
                ("Theme", "Theme", None, []),
                ("Night mode", "Theme", None, [])):
            entry = qh_fill.entries_of({words: True})[0]
            self.assertEqual(qh_fill.Filler.named_with(entry, name, offers),
                             want, (words, name, offers))

    def test_an_option_said_with_words_of_its_list(self):
        for value, name, option, want in (
                ("Water damage", "Kind of damage:", "Water", True),
                ("Window seat", "Seat", "Window", True),
                ("Water", "Kind of damage:", "Water", True),
                ("Water damage", "Cause", "Water", False),
                ("Water damage in the kitchen", "Kind of damage", "Water",
                 False),
                ("damage", "Kind of damage", "", False),
                ("Fire damage", "Kind of damage", "Water", False)):
            self.assertEqual(qh_fill.says_option(value, name, option), want,
                             (value, name, option))

    def test_what_a_yes_means_for_each_kind(self):
        def control(kind, label, group=""):
            return qh_page.Control(kind, label, (9, 9, 9, 9), None, group)
        view = types.SimpleNamespace(page=qh_page.Page([
            control("list", "Insurance"), control("list", "Theme"),
            control("tick", "Newsletter"), control("text", "Name"),
            control("choice", "Yes", "Any luggage?"),
            control("choice", "No", "Any luggage?"),
            control("choice", "Small", "Size"),
            control("choice", "Large", "Size"),
            control("choice", "Automatic address"),
            control("choice", "Fixed address")]))
        filler = qh_fill.Filler.__new__(qh_fill.Filler)
        filler.asked, filler.book, filler.pages = {}, None, [view]
        for given, want in (
                ({"Insurance": True}, [(5, "Insurance", True)]),
                ({"Insurance": "Yes"}, [(5, "Insurance", "Yes")]),
                ({"Insurance": "no"}, [(5, "Insurance", "no")]),
                ({"Dark theme": True}, [(3, "Theme", "Dark")]),
                ({"Dark theme": "on"}, [(3, "Theme", "Dark")]),
                ({"Dark theme": False}, []),
                ({"Theme": "Dark"}, [(5, "Theme", "Dark")]),
                ({"Newsletter": "off"}, [(5, "Newsletter", False)]),
                ({"Name": True}, []),
                ({"Any luggage?": False}, [(5, "No", True)]),
                ({"Any luggage?": "yes"}, [(5, "Yes", True)]),
                ({"Large size": True}, [(4, "Large", True)]),
                ({"Address": "Fixed"}, [(4, "Fixed address", True)]),
                ({"Address": "Main road 1"}, [])):
            got = filler.options(view, qh_fill.entries_of(given)[0])
            best = max([s for s, _ in got] or [0])
            self.assertEqual([(s, c.label, v) for s, sets in got
                              for c, v in sets if s == best], want, given)

    def test_a_step_that_was_cut_short_leaves_what_is_not_done(self):
        class Stopped(RuntimeError):
            pass

        def run(filler):
            filler.entries[0].done = filler.entries[2].done = True
            raise Stopped("the user took the mouse")
        ctx = {}
        hands = types.SimpleNamespace(
            Stopped=Stopped, maps_do=lambda *a: None, finder=lambda c: None)
        with mock.patch.object(qh_fill.Filler, "run", run), \
                self.assertRaises(Stopped):
            qh_fill.run(hands, ctx, {
                "values": {"From": "Rome", "To": "Oslo", "Guest": {
                    "Name": "Ana", "Phone": "12"}},
                "if_there": {"terms": True}, "next": "Go on"})
        self.assertEqual(ctx["_left"], {
            "values": {"To": "Oslo", "Guest": {"Phone": "12"}},
            "if_there": {"terms": True}, "next": "Go on"})

    def test_two_readings_of_one_label(self):
        for a, b, yes in (
                ("I accept the terms", "1 accept the terms", True),
                ("Bring a bicycle", "Bring a bicyc1e", True),
                ("Address 1", "Address 2", False), ("Name", "Fame", False),
                ("Password for guests", "Password", False)):
            self.assertEqual(qh_fill.same(a, b), yes, (a, b))

    def test_what_a_field_may_show_of_its_value(self):
        mail = "ana.costa@example.com"
        for value, held, yes in (
                ("Ana Costa", "Ana Cosla", True),   # misread
                (mail, "ana.costa@exam", True),     # its end is hidden
                (mail, "sta@example.com|", True),   # ...its start
                ("Lisbon", "Lisbon (LIS)", True),   # chosen from a list
                ("2026-10-03", "DD/MM/YYYY", True),  # it was not read
                ("2026-10-03", "03/10/2026", True),  # in the field's order
                ("3.10.2026", "Oct 3, 2026", True),
                ("2026-10-03", "03/03/2026", False),
                ("2026-10-03", "03/10/2020", False),
                ("+34 600 100 200", "+34600100200", True),
                ("M", "N", True),                   # too short to be sure
                ("Lisbon", "Madrid", False),        # that of another field
                ("Lisbon", "Ana Costa", False),
                (mail, "ben.moss@example.org", False)):
            self.assertEqual(qh_fill.alike(value, held), yes, (value, held))

    def test_what_says_that_it_is_loading(self):
        for words, yes in (("Loading…", True), ("Please wait", True),
                           ("Loading your trips ...", True),
                           ("Loading dock times", False),
                           ("Checking account", False), ("Cargando", True)):
            self.assertEqual(qh_fill.says_loading([qh_text.Piece(
                words, 0, 0, 9, 9, 90, (), ())]), yes, words)

    def test_a_page_that_loads_is_read_once(self):
        """Then it is only watched, until something else is there."""
        loading = np.full((400, 600, 3), 240, np.uint8)
        loading[190:204, 270:330:4] = 30
        page = loading.copy()
        page[20:380:12, 20:580] = 30
        shown, read, now = [loading] * 5 + [page] * 9, [], [0.0]

        def reads(picture, scale, stopped=None):
            read.append(picture)
            return [qh_text.Piece("Loading\u2026" if picture is loading else
                                  "Basket", 270, 190, 60, 14, 90, (), ())]

        def nap(seconds):
            now[0] += seconds
        f = types.SimpleNamespace(
            clock=lambda: now[0], stopped=lambda: False, nap=nap,
            area=lambda: None, grab=lambda rect: (shown.pop(0), 1.0),
            reader=types.SimpleNamespace(read=reads))
        self.assertTrue(qh_fill.wait_loaded(f))
        self.assertEqual((len(shown), len(read)), (8, 1))
        self.assertFalse(qh_fill.wait_loaded(f))

    def test_a_message_that_changes_at_every_look_is_not_waited_for(self):
        """A stopwatch on the page: it went on until the user stopped it."""
        now, looks = [0.0], iter(range(100000))

        def nap(seconds):
            now[0] += seconds
        job = qh_fill.Filler.__new__(qh_fill.Filler)
        job.f = types.SimpleNamespace(clock=lambda: now[0], nap=nap)
        job.look = lambda: types.SimpleNamespace(
            same_page=lambda old: True,
            news=lambda old: "since %d" % next(looks))
        self.assertEqual(job.arrive(object())[0], "same")
        self.assertLess(now[0], qh_target.WAIT_S + 0.1)

    def test_what_binds(self):
        for words, yes in (
                ("By continuing you accept our terms", True),
                ("Your card will be charged now", True),
                ("This cannot be undone", True),
                ("Choose a seat and continue", False)):
            self.assertEqual(bool(qh_fill.BINDS.search(words)), yes, words)

    def test_a_greyed_out_next_is_no_failure_when_all_is_filled(self):
        """As the Next of a bar to search in, on a page that seems cut off."""
        for wanted, grey in ((["To"], True), ([], True), ([], False)):
            filler = qh_fill.Filler.__new__(qh_fill.Filler)
            filler.book = filler.ahead = filler.forward = None
            filler.pages, filler.scrolled = [0], set()
            filler.wanted = lambda wanted=wanted: wanted
            filler.scroll = lambda view: filler.scrolled.add(1)
            filler.press = lambda *a, **k: self.fail("pressed")
            filler.press_next = lambda view, *name: "pressed"
            view = types.SimpleNamespace(
                cut_off=lambda: True, dim=lambda box, grey=grey: grey,
                button=lambda words: ("Next", (0, 0, 9, 9)),
                page=types.SimpleNamespace(texts=[]))
            self.assertEqual(filler.go_on(view), None if grey and not wanted
                             else "pressed", (wanted, grey))

    def test_next_is_never_a_button_that_sends(self):
        for words in qh_fill.NEXT:
            self.assertIsNone(qh_moves.CAREFUL.search(words), words)


def why_not():
    for name in ("PySide6", "evdev", "numpy"):
        if importlib.util.find_spec(name) is None:
            return "needs " + name
    return qh_text.Reader().error()


WHY_NOT = why_not() if sys.platform.startswith("linux") else "Linux only"


def click(words):
    return {"tool": "click", "args": {"text": words}}


def fill(values, **more):
    return {"tool": "fill", "args": dict(more, values=values)}


@unittest.skipIf(WHY_NOT, WHY_NOT)
class OpenListTests(unittest.TestCase):
    """What came up after the click on a field: a list, or only the line
    around the field, and the one that is gone from another field."""

    BLUE = (61, 174, 233)

    def page(self, focus):
        s = Sheet(700, 300)
        for name, x, y, w in (("Folder", 100, 50, 540), ("Filter", 100, 90,
                              200), ("Exclude", 380, 90, 260)):
            s.words(name, x - 66, y + 10)
            s.frame(x, y, w, 31, self.BLUE if name == focus else None)
        s.words("/usr/li", 110, 60)
        return s

    def opened(self, after, more=(), wait_s=0.8, late=None):
        """What popup() finds; late: (seconds, what there is then)."""
        before, now = self.page("Exclude"), [0.0]
        self.now = now
        f = types.SimpleNamespace(
            before=before.a, pieces=after.pieces + [
                qh_text.Piece(text, x, y, w, h, 80, ((text, x, w),))
                for text, x, y, w, h in more], clock=lambda: now[0],
            nap=lambda s: now.__setitem__(0, now[0] + s),
            _changed=qh_target.changed_cells)
        filler = qh_fill.Filler.__new__(qh_fill.Filler)
        filler.f = f
        view = types.SimpleNamespace(full=after.a, scale=1.0,
                                     frame=(0, 0, 700, 300))

        def look():
            if late and now[0] >= late[0]:
                f.pieces, view.full = late[1].pieces, late[1].a
            return view
        filler.look = look
        got = filler.popup(view, (100, 50, 540, 31), wait_s)
        return got and [p.text for p in got[0]]

    def listed(self, rows):
        s = self.page("Folder")
        s.rect(100, 82, 540, 4 + 24 * len(rows), s.ground)
        s.frame(100, 82, 540, 4 + 24 * len(rows))
        s.pieces = [p for p in s.pieces if p.y < 80]
        for i, row in enumerate(rows):
            s.words(row, 110, 90 + 24 * i, h=9)
        return self.opened(s)

    def test_the_line_around_another_field_is_no_list(self):
        for more in ([], [("[1]", 379, 91, 4, 9)], [("|", 379, 91, 2, 20)],
                     [("1", 379, 91, 3, 9), ("I", 638, 91, 3, 9)]):
            self.assertIsNone(self.opened(self.page("Folder"), more), more)

    def test_a_field_that_is_typed_in_opens_nothing(self):
        """The caret says so. A tooltip comes up after a moment, right of the
        pointer."""
        s = self.page("Folder")
        s.rect(160, 56, 1, 19, s.ink)
        tip = Sheet(700, 300)
        tip.a, tip.pieces = s.a.copy(), list(s.pieces)
        tip.rect(372, 85, 280, 24, (255, 255, 220))
        tip.frame(372, 85, 280, 24)
        tip.words("Where to look", 380, 91)
        self.assertIsNone(self.opened(s, late=(0.6, tip)))
        self.assertLess(self.now[0], 0.3)

    def test_lists(self):
        for rows in (["None"], ["1", "2", "3"], ["M", "L"],
                     ["Home", "Office", "Other"]):
            self.assertEqual(self.listed(rows), rows)


class Driver(unittest.TestCase):
    """The programs of gym/forms.py and the others, without a model."""

    FLIGHT = {"From": "Madrid", "To": "Lisbon", "Passenger": "Ana Costa",
              "E-mail": "ana@example.com", "direct": True}

    def drive(self, program, *calls, **more):
        """([(text, error?)] of the calls, what the program holds then).
        more: environment variables."""
        with tempfile.TemporaryDirectory() as folder:
            log, plan = (os.path.join(folder, n) for n in ("log", "plan"))
            with open(plan, "w", encoding="utf-8") as f:
                json.dump([c if isinstance(c[0], str) else
                           ["run_actions", {"actions": c}] for c in calls], f)
            app = {"trip": ["trip.py", log, "3"],
                   "settings": ["office.py", "settings", log],
                   "contacts": ["office.py", "contacts", log]}.get(
                       program, ["forms.py", program, log])
            if program in ("below", "beside", "late", "must", "hint"):
                app = ["suggest.py", program, log]
            env = {k: v for k, v in os.environ.items() if k not in (
                "WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET")}
            env.update(more, QWEN_HANDS_BOOKS=os.path.join(folder, "books"),
                       QWEN_HANDS_PREPARED=os.path.join(folder, "prepared"))
            p = subprocess.run(
                [sys.executable, os.path.join(GYM, "simdesk.py"), "--plan",
                 plan, os.path.join(GYM, app[0])] + app[1:], env=env,
                capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr[-2000:])
            answers = [json.loads(line) for line in p.stdout.splitlines()
                       if line.startswith("{")]
            if not os.path.exists(log):
                return [(a["text"], a["error"]) for a in answers], None
            with open(log, encoding="utf-8") as f:
                if program == "trip":
                    done = [json.loads(line) for line in f if '"done"' in line]
                    state = [d["data"] for d in done]
                else:
                    state = json.load(f)
        return [(a["text"], a["error"]) for a in answers], state


class FormTests(Driver):
    def test_a_booking_over_five_pages_in_one_call(self):
        answers, booked = self.drive("trip", [click("New trip"), fill({
            "From": "Madrid", "To": "Lisbon", "Trip": "One way", "Adults": 2,
            "Extra luggage": True, "Seat": "Window", "Meal": "Vegetarian",
            "Name": "Ana Costa", "E-mail": "ana@example.com",
            "Payment": "Pay later at the station"}, if_there={
                "terms": True, "Insurance": False}),
            click("Confirm booking"), click("Book it"),
            {"tool": "wait", "args": {"text": "Booking code"}}])
        self.assertFalse(answers[-1][1], answers)
        self.assertEqual(booked, [{
            "adults": 2, "children": 0, "meal": "Vegetarian",
            "kind": "One way", "from": "Madrid", "to": "Lisbon",
            "luggage": True, "seat": "Window seat", "name": "Ana Costa",
            "email": "ana@example.com", "pay": "Pay later at the station",
            "terms": True}])

    def test_guessed_labels_a_refusal_and_a_page_further_back(self):
        answers, state = self.drive("claim", [click("New claim"), fill({
            "Policy number": "KT204518", "Surname": "Moreno",
            "Type of damage": "Water", "Date": "14.03.2026", "Cause": "Roof",
            "Injured": False, "Witness": True, "Witness name": "Pia Lund",
            "Phone": "600 222 333", "Call": "Evening"})],
            ["do", {"fix": {"values": {
                "Was anybody hurt?": "No", "Injured": None,
                "Estimated cost": 1200}}}],
            [click("Everything above is true"), click("Send claim"),
             click("Send now")])
        first, second, third = answers
        self.assertTrue(first[1])
        self.assertIn("Please answer both questions", first[0])
        self.assertIn("'Cause' was taken for 'Where from:'", first[0])
        self.assertFalse(second[1], second)
        self.assertIn("[Send claim]", second[0])  # on to the last page
        self.assertFalse(third[1], third)
        self.assertEqual(state, {
            "policy": "KT204518", "surname": "Moreno", "kind": "Water",
            "source": "Roof", "report": "", "day": "14.03.2026",
            "cost": 1200, "hurt": "No", "witness": "Yes",
            "witness_name": "Pia Lund", "phone": "600 222 333",
            "call": ["Evening"], "texts": False, "true": True, "sent": 1})

    def test_boxes_in_one_row_in_the_light_look(self):
        """Their pale edges are read as signs between the words. The one that
        was asked for is ticked, not the first of the row."""
        empty = tempfile.TemporaryDirectory()  # none of this PC's settings
        self.addCleanup(empty.cleanup)
        for wanted in ("Evening", ["Morning", "Evening"]):
            answers, state = self.drive("claim", [click("New claim"), fill({
                "Policy number": "KT204518", "Surname": "Moreno",
                "Kind of damage": "Water", "Day": "14.03.2026",
                "Where from": "Roof", "Estimated cost": 1200,
                "Was anybody hurt?": "No", "Is there a witness?": "No",
                "Phone": "600 222 333", "Call": wanted})], FORMS_LOOK="light",
                XDG_CONFIG_HOME=empty.name)
            self.assertFalse(answers[0][1], answers)
            self.assertIn("filled 10 of 10", answers[0][0])
            self.assertIn("[ ] Afternoon", answers[0][0])
            self.assertEqual(sorted(state["call"]), sorted(
                wanted if isinstance(wanted, list) else [wanted]))

    def test_what_a_correction_gives_is_not_missing_under_the_old_label(self):
        """Else the AI goes back through the pages to see whether it is."""
        answers, state = self.drive("claim", [click("New claim"), fill({
            "Policy number": "KT204518", "Surname": "Moreno",
            "Type of damage": "Water", "Date": "14.03.2026", "Cause": "Roof",
            "Amount": "1200", "Injured": False, "Witness": True,
            "Witness name": "Pia Lund", "Phone": "600 222 333",
            "Call": "Evening", "Text messages": False})],
            ["do", {"fix": {"values": {
                "Estimated cost": "1200", "Was anybody hurt?": "No"}}}])
        self.assertTrue(answers[0][1], answers)
        self.assertFalse(answers[1][1], answers)
        self.assertNotIn("not placed", answers[1][0])
        self.assertEqual((state["cost"], state["hurt"], state["phone"]),
                         (1200, "No", "600 222 333"))

    def test_a_list_that_came_up_is_asked_for_the_values_without_a_place(self):
        """The page would go on without it, and the way back is long. A guess
        is told, and nothing is sent on it before the AI has seen it."""
        send = [click("Everything above is true"), click("Send claim")]
        values = {"Policy number": "KT204518", "Surname": "Moreno",
                  "Kind of damage": "Water", "Day": "14.03.2026",
                  "Estimated cost": 1200, "Was anybody hurt?": "No",
                  "Is there a witness?": "No", "Phone": "600 222 333"}
        answers, state = self.drive("claim", [click("New claim"), fill(dict(
            values, Cause="Roof")), send[0]], send[1:])
        self.assertFalse(answers[0][1], answers)
        self.assertIn("'Cause' was taken for 'Where from:'", answers[0][0])
        self.assertEqual((state["source"], state["phone"]),
                         ("Roof", "600 222 333"))
        del values["Kind of damage"]
        answers, state = self.drive("claim", [click("New claim"), fill(dict(
            values, Cause="Roof", **{"What happened": "Water damage"})),
            send[0]], send[1:])
        self.assertFalse(answers[0][1], answers)
        self.assertIn("'What happened' was taken for 'Kind of damage:': it "
                      "offers 'Water'", answers[0][0])
        self.assertEqual((state["kind"], state["source"]), ("Water", "Roof"))
        answers, state = self.drive("claim", [click("New claim"), fill(dict(
            values, Cause="Hail", **{"Kind of damage": "Water"})),
            send[0]], send[1:])
        self.assertTrue(answers[0][1], answers)
        self.assertIn("not placed: 'Cause'", answers[0][0])
        self.assertEqual(state["source"], "")

    def test_a_wait_for_the_proof_does_not_hide_it(self):
        """A plan that ends with a wait for the words that finish waits for,
        too: they were there before the last step, but not before the click."""
        name = "Dan Frost"
        plan = [click("New contact"), fill({
            "Name": name, "Phone": "777 888", "City": "Bath"}),
            click("Save"), {"tool": "wait", "args": {"text": name}}]
        for steps in (plan, plan[:-1]):
            start = time.monotonic()
            answers, _ = self.drive("contacts", ["run_actions", {
                "actions": steps, "finish": {"when": name, "say": "Added."}}])
            self.assertIn("TASK DONE: Added.", answers[0][0])
            self.assertLess(time.monotonic() - start, 30)

    def test_from_the_last_page_back_to_a_field_of_the_second(self):
        """Without a word from the AI about the way, and the answer before
        says so: else it walks back by itself and writes everything again."""
        answers, state = self.drive("claim", [click("New claim"), fill({
            "Policy number": "KT204518", "Surname": "Moreno",
            "Kind of damage": "Water", "Where from": "Roof",
            "Day": "14.03.2026", "Amount": "1200",
            "Was anybody hurt?": "No", "Is there a witness?": "No",
            "Phone": "600 222 333", "Evening": True})],
            ["do", {"fix": {"values": {"Estimated cost": "1200"}}}],
            [click("Everything above is true"), click("Send claim"),
             click("Send now")])
        self.assertTrue(answers[0][1], answers)
        self.assertIn("not placed: 'Amount'", answers[0][0])
        self.assertIn('do(fix={"values": {"Estimated cost": ...}}) is enough '
                      "and goes back to earlier pages by itself",
                      answers[0][0])
        self.assertFalse(answers[1][1], answers)
        self.assertIn("Step 5 of 5", answers[1][0])
        self.assertEqual((state["cost"], state["source"], state["sent"]),
                         (1200, "Roof", 1))

    def test_a_guess_gives_way_to_the_right_label(self):
        control = qh_page.Control("list", "Where from:", (9, 9, 9, 9))
        for label, bad, said in (("Cause", 1, 0), ("Cause of the delay", 0, 1),
                                 ("Phone", 0, 0), ("Where from:", 0, 0)):
            filler = qh_fill.Filler.__new__(qh_fill.Filler)
            entry = qh_fill.entries_of({"Cause": "Roof"})[0]
            filler.weak = [(entry, control, qh_fill.GUESS, 2)]
            filler.titles, filler.ctx, filler.book = {"Where from:"}, {}, None
            filler.session = set
            filler.seen = [(2, control), (3, qh_page.Control(
                "list", label, (9, 9, 9, 9)))]
            out, wrong = filler.doubts()
            self.assertEqual((len(wrong), len(out)), (bad, said),
                             (label, out, wrong))


class PlaceTests(Driver):
    def test_one_long_page_with_a_switch_a_counter_and_a_long_list(self):
        answers, state = self.drive("apply", [fill({
            "First name": "Ines", "Last name": "Prado",
            "E-mail": "ines@example.com", "Country": "Spain",
            "I have a job at the moment": True, "Employer": "Paper & Light",
            "Notice period": "3 months", "Years of experience": 6,
            "Languages": ["Spanish"], "How did you hear about us?": "Website",
            "Message": "Please call after five.",
            "I agree to the privacy notice": True}),
            click("Send application")])
        self.assertFalse(answers[-1][1], answers)
        self.assertEqual(state, {
            "first": "Ines", "last": "Prado", "email": "ines@example.com",
            "country": "Spain", "working": True, "employer": "Paper & Light",
            "notice": "3 months", "years": 6, "languages": ["Spanish"],
            "heard": "Website", "message": "Please call after five.",
            "agree": True, "sent": 1})

    def test_values_on_other_tabs(self):
        answers, state = self.drive("router", [fill({
            "Wi-Fi": {"Name": "Atico", "Channel": 6},
            "Guests": {"Guest network": True, "Name": "Visitas",
                       "Password": "green-door-7", "Switch off after": 4},
            "Night mode": True, "From": "23:30"}), click("Apply")])
        self.assertFalse(answers[-1][1], answers)
        self.assertEqual({k: state[k] for k in (
            "name", "channel", "guests", "guest_name", "guest_password",
            "hours", "night", "from", "to", "saved")}, {
                "name": "Atico", "channel": "6", "guests": True,
                "guest_name": "Visitas", "guest_password": "green-door-7",
                "hours": 4, "night": True, "from": "23:30", "to": "06:00",
                "saved": 1})

    def test_a_value_that_was_told_for_the_wrong_tab(self):
        answers, state = self.drive("settings", [fill({
            "Appearance": {"Theme": "System"},
            "Notifications": {"play sounds": False,
                              "Summary by e-mail": "Never"},
            "Privacy": {"Send crash reports": True}}), click("Save")])
        self.assertFalse(answers[0][1], answers)
        self.assertEqual([state[k] for k in (
            "theme", "sounds", "digest", "crash")],
            ["System", False, "Never", True])

    def test_guessed_labels_given_by_tab(self):
        answers, state = self.drive("router", [fill({
            "Band": "5 GHz", "Internet": {
                "Fixed address": True, "Address": "192.168.4.2",
                "Gateway": "192.168.4.1"},
            "Times": {"Night mode": True, "Start": "23:30"}}),
            click("Apply")], ["do", {"fix": {"values": {"From": "23:30"}}}])
        self.assertIn("not placed: 'Start'. filled 5 of 6", answers[0][0])
        self.assertNotIn("came up and has no value", answers[0][0])
        self.assertFalse(answers[1][1], answers)
        self.assertEqual([state[k] for k in (
            "band", "address", "ip", "gateway", "night", "from", "saved")], [
                "5 GHz", "Fixed address", "192.168.4.2", "192.168.4.1", True,
                "23:30", 1])

    def test_a_last_step_without_effect_and_a_short_text_with_the_caret(self):
        answers, _ = self.drive("router", [click("Times"), click("Night mode")
                                           ], [fill({"To": "07:15"})])
        self.assertIn("ran 2 actions. The last step changed nothing that can "
                      "be seen.", answers[0][0])
        self.assertIn("| To: 07:15 |", answers[1][0])

    def test_a_value_does_not_go_into_a_field_that_only_sounds_like_it(self):
        want = {"name": "Home", "password": "", "guests": True,
                "guest_name": "Taller", "guest_password": "blue-lamp-31",
                "saved": 1}
        for values in ({"Password for guests": "blue-lamp-31",
                        "Name for guests": "Taller", "Guest network": True},
                       {"Password for the guest network": "blue-lamp-31",
                        "Guest name": "Taller", "Guest network": True}):
            answers, state = self.drive("router", [fill(values),
                                                   click("Apply")])
            self.assertFalse(answers[-1][1], answers)
            self.assertEqual({k: state[k] for k in want}, want, values)

    def test_the_tab_the_plan_went_to_is_the_one_that_is_meant(self):
        first = {"Name of the network": "Atico", "Password": "lime-green-42",
                 "Channel": "6"}
        guests = {"Guest network": True, "Name": "Visitas",
                  "Password": "green-door-7", "Off after": "4 hours"}
        want = {"name": "Atico", "password": "lime-green-42", "channel": "6",
                "guests": True, "guest_name": "Visitas",
                "guest_password": "green-door-7", "hours": 4, "saved": 1}
        answers, state = self.drive(
            "router", [fill(first), click("Guests"), fill(guests)],
            [click("Apply")])
        self.assertFalse(answers[0][1], answers)
        self.assertIn("Password for guests: (dots)", answers[0][0])
        self.assertEqual({k: state[k] for k in want}, want, answers)

    def test_a_label_that_names_the_tab_the_plan_went_to(self):
        answers, state = self.drive("router", [fill({
            "Name of the network": "Atico", "Password": "hollow-lime-42"}),
            click("Guests"), fill({
                "Guest network": True, "Name of the guest network": "Visitas",
                "Guest password": "green-door-7"}), click("Apply")])
        self.assertFalse(answers[0][1], answers)
        self.assertEqual([state[k] for k in (
            "name", "password", "guest_name", "guest_password")],
            ["Atico", "hollow-lime-42", "Visitas", "green-door-7"])

    def test_what_fits_two_places_alike_is_not_set(self):
        answers, state = self.drive("router", [
            click("Guests"), fill({"Guest network": True}),
            click("System")], [fill({"Name of the guest network": "Visitas"})],
            [click("Apply")])
        self.assertTrue(answers[1][1], answers)
        self.assertIn("alike", answers[1][0])
        self.assertNotIn("Visitas", (state["name"], state["guest_name"]))

    def test_it_stops_and_tells_what_is_there(self):
        answers, state = self.drive(
            "settings", [fill({"Theme": "Purple"}), click("Save")],
            ["do", {"fix": {"values": {"Theme": "Dark", "Colour": "Red"}}}],
            ["do", {"fix": {"values": {"Update channel": "Beta"}}}])
        first, second, third = answers
        self.assertIn("has no 'Purple'; it offers: Light, Dark, System",
                      first[0])
        self.assertTrue(first[1])
        self.assertIn("not placed: 'Colour'", second[0])
        self.assertTrue(second[1])
        self.assertFalse(third[1], third)
        self.assertEqual((state["theme"], state["channel"], state["saved"]),
                         ("Dark", "Beta", 1))

    def test_an_option_that_was_given_as_a_yes(self):
        answers, state = self.drive("settings", [fill({
            "Dark theme": True, "Share location": False}), click("Save"),
            {"tool": "wait", "args": {"text": "Settings saved"}}],
            [fill({"Purple theme": True}), click("Save")])
        self.assertFalse(answers[0][1], answers)
        self.assertNotIn("did not change", answers[0][0])
        self.assertTrue(answers[1][1], answers)
        self.assertIn("not placed: 'Purple theme'", answers[1][0])
        self.assertEqual((state["theme"], state["location"], state["saved"]),
                         ("Dark", False, 1))

    def test_a_program_that_tells_its_tree_is_known_at_the_first_visit(self):
        answers, _ = self.drive("claim", ["hook", {
            "event": "request", "prompt": "x", "always": True}],
            SIM_TREE="1")
        for words in ("Policy number; Surname", "Kind of damage (Please "
                      "choose / Water", "[ ] Everything above is true"):
            self.assertIn(words, answers[0][0])
        self.assertNotIn("Not seen yet", answers[0][0])

    def test_nothing_from_one_tab_is_typed_on_the_next(self):
        """The guest name lies where the password was."""
        typed = os.path.join(tempfile.mkdtemp(), "typed")
        self.drive("router", ["run_actions", {"actions": [fill({
            "Name of the network": "Atico", "Password": "correct horse",
            "Guests": {"Guest network": True, "Name for guests": "Visit",
                       "Password for guests": "welcome123"}})]}],
            SIM_TYPED=typed)
        with open(typed, encoding="utf-8") as f:
            self.assertEqual(f.read().count("correct horse"), 1)

    def test_a_wait_ends_when_a_question_stands_in_the_way(self):
        plan = [["run_actions", {"actions": [
            fill({"Name of the network": "Atico", "Password": "short"}),
            click("Apply"), {"tool": "wait", "args": {
                "text": "settings are saved", "ms": 15000}}]}]]
        t = time.monotonic()
        answers, state = self.drive("router", *plan)
        self.assertLess(time.monotonic() - t, 14)
        self.assertTrue(answers[0][1])
        self.assertIn("needs at least 8 characters", answers[0][0])

    def test_a_wait_for_a_change_counts_the_step_before_it(self):
        t = time.monotonic()
        answers, _ = self.drive("router", ["run_actions", {"actions": [
            click("Guests"), {"tool": "wait", "args": {
                "until_change": True, "ms": 15000}}]}])
        self.assertLess(time.monotonic() - t, 14)
        self.assertFalse(answers[0][1], answers)
        self.assertNotIn("did not change", answers[0][0])


class SuggestedTests(Driver):
    def test_suggestions_take_neither_the_next_value_nor_the_next_click(self):
        """The list under a field covers the next one, or takes the click
        that was meant for it: "Lisbon" went into From."""
        for kind in ("below", "beside", "late"):
            with self.subTest(kind):
                answers, state = self.drive(kind, [fill({
                    "From": "Madrid", "To": "Lisbon",
                    "Passenger": "Ana Costa", "E-mail": "ana@example.com",
                    "Direct flights only": True}), click("Search")])
                self.assertFalse(answers[0][1], answers[0][0])
                self.assertEqual(state, self.FLIGHT)

    def test_a_list_left_open_by_the_last_value_does_not_take_the_click(self):
        for kind in ("below", "late"):
            with self.subTest(kind):
                answers, state = self.drive(kind, [fill({
                    "Passenger": "Ana Costa", "To": "Lisbon"}),
                    click("Search")], [fill({"From": "Madrid"}),
                                       click("Search")])
                self.assertEqual([a[1] for a in answers], [False] * 2,
                                 answers)
                self.assertEqual((state["From"], state["To"],
                                  state["Passenger"]),
                                 ("Madrid", "Lisbon", "Ana Costa"))

    def test_the_same_with_single_steps(self):
        def into(field, text):
            return {"tool": "type_text", "args": {"field": field,
                                                  "text": text}}
        for kind in ("below", "beside", "late"):
            with self.subTest(kind):
                answers, state = self.drive(kind, [
                    into("From", "Madrid"), into("To", "Lisbon"),
                    into("Passenger", "Ana Costa"),
                    into("E-mail", "ana@example.com"),
                    click("Direct flights only"), click("Search")])
                self.assertFalse(answers[0][1], answers[0][0])
                self.assertEqual(state, self.FLIGHT)

    def test_a_suggestion_can_still_be_clicked(self):
        answers, state = self.drive("below", [
            {"tool": "type_text", "args": {"field": "From", "text": "Mad"}},
            click("Madrid Torrejon (TOJ)"),
            {"tool": "type_text", "args": {"field": "To", "text": "Lis"}},
            click("Lisbon (LIS)"), click("Search")])
        self.assertFalse(answers[0][1], answers[0][0])
        self.assertEqual((state["From"], state["To"]),
                         ("Madrid Torrejon (TOJ)", "Lisbon (LIS)"))

    def test_a_field_that_was_emptied_is_told(self):
        """Also with single calls, whatever they answer with."""
        for look in (False, True, "small"):
            answers, state = self.drive("must", *[["type_text", {
                "field": field, "text": text, "look_after": look}]
                for field, text in (("From", "Madrid"), ("To", "Lisbon"),
                                    ("Passenger", "Ana Costa"))],
                ["click", {"text": "Search", "look_after": look}])
            said = [a[0] for a in answers]
            self.assertEqual([a[1] for a in answers], [False] * 4, said)
            self.assertEqual((state["From"], state["To"]), ("", ""))
            for name in ("From", "To"):
                self.assertEqual(sum("%r did not keep" % name in t
                                     for t in said), 1, (look, name, said))

    def test_lines_of_help_under_a_field_are_no_list(self):
        """They look like the rows of one, and the field has an arrow, but it
        can be typed in: nothing may be added to what stands in it."""
        answers, state = self.drive("hint", [fill({
            "From": "Madrid", "To": "Palma de Mallorca",
            "Passenger": "Ana Costa", "E-mail": "ana@example.com",
            "Direct flights only": True}), click("Search")])
        self.assertFalse(answers[0][1], answers[0][0])
        self.assertEqual(state, dict(self.FLIGHT, To="Palma de Mallorca"))

    def test_a_field_that_wants_a_choice_from_its_list(self):
        """It is emptied when it is left without one."""
        answers, state = self.drive("must", [fill({
            "From": "Oslo", "To": "Lisbon (LIS)", "Passenger": "Ana Costa"}),
            click("Search")])
        self.assertFalse(answers[0][1], answers[0][0])
        self.assertEqual((state["From"], state["To"], state["Passenger"]),
                         ("Oslo (OSL)", "Lisbon (LIS)", "Ana Costa"))
        answers, state = self.drive("must", [fill({
            "From": "Madrid", "To": "Oslo"}), click("Search")])
        self.assertTrue(answers[0][1], answers[0][0])
        self.assertIn("Madrid Barajas (MAD)", answers[0][0])
        self.assertIn("Madrid Torrejon (TOJ)", answers[0][0])
        self.assertIsNone(state)  # Search was not clicked

    def test_what_sends_is_never_pressed(self):
        answers, state = self.drive("apply", [fill({
            "First name": "Ines", "Favourite colour": "Blue"})])
        self.assertTrue(answers[0][1])
        self.assertIn("not placed: 'Favourite colour'", answers[0][0])
        self.assertEqual((state["first"], state["sent"]), ("Ines", 0))


if __name__ == "__main__":
    unittest.main()
