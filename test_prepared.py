import os
import tempfile
import unittest

import qh_prepared as p

ADD = {"name": "add", "inputs": ["who", "at"], "about": "adds\none",
       "actions": [{"tool": "type_text", "args": {"field": "Name",
                                                  "text": "Mr {who}"}},
                   {"tool": "click", "args": {"points": "{at}"}}]}


class PreparedTests(unittest.TestCase):
    def setUp(self):
        self.f = {"add": p.checked(ADD)}

    def test_fills_blanks_and_keeps_types(self):
        got = p.expand([["add", {"who": "Ana", "at": [[1, 2]]}],
                        {"tool": "press", "args": {"keys": "Return"}}], self.f)
        self.assertEqual(got[0]["args"]["text"], "Mr Ana")
        self.assertEqual(got[1]["args"]["points"], [[1, 2]])
        self.assertEqual(got[2]["tool"], "press")

    def test_a_value_with_braces_is_not_filled_again(self):
        got = p.expand([["add", {"who": "{at}", "at": 1}]], self.f)
        self.assertEqual(got[0]["args"]["text"], "Mr {at}")

    def test_wrong_calls_say_why(self):
        for calls, word in (([["sub", {}]], "add"), ([["add", {"who": 1}]],
                            "who, at"), ([], "calls"), ([["add", 3]], "call 1"),
                            ("add", "calls"), ([["add"]], "takes")):
            with self.assertRaisesRegex(ValueError, word):
                p.expand(calls, self.f)

    def test_too_many_actions(self):
        with self.assertRaisesRegex(ValueError, "at most"):
            p.expand([["add", {"who": "a", "at": 1}]] * 51, self.f)

    def test_a_blank_needs_an_input(self):
        with self.assertRaisesRegex(ValueError, "at"):
            p.checked(dict(ADD, inputs=["who"]))

    def test_no_fixed_places(self):
        for args in ({"points": [[4, 5]]}, {"x": 4, "y": 5, "amount": 1}):
            with self.assertRaisesRegex(ValueError, "words"):
                p.checked(dict(ADD, actions=ADD["actions"] + [
                    {"tool": "click", "args": args}]))

    def test_saved_and_loaded(self):
        path = os.path.join(tempfile.mkdtemp(), "x", "f.json")
        p.save(path, self.f)
        self.assertEqual(p.load(path), self.f)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(p.load(path + "no"), {})
        self.assertEqual(p.described(self.f), "add(who, at): adds one")


if __name__ == "__main__":
    unittest.main()
