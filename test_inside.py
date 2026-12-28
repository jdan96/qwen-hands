"""The pages that a program tells of itself, with those not in view
(qh_inside), from pretend accessibility trees."""

import unittest

import qh_inside
import qh_pages
import qh_tree


class Tree:
    """offers: {name of a closed list: its options}; named: {name of a node:
    the text it is labelled by}."""

    def __init__(self, offers=None, named=None):
        self.offers, self.named, self.asked = offers or {}, named or {}, 0

    def unfold(self, nodes, most):
        self.asked += 1
        for n in nodes:
            for words in self.offers.get(n.path, ())[:most]:
                n.inner.append(node("menu item", words))

    def labelled(self, nodes):
        return {(n.bus, n.path): self.named[n.path] for n in nodes
                if n.path in self.named}


def node(role, name="", *inner, path=None, states=("showing", "visible")):
    n = qh_tree.Node(":1", path or "%s/%s/%d" % (role, name, node.n))
    node.n += 1
    n.role, n.name, n.inner, n.states = role, name, list(inner), set(states)
    return n


node.n = 0


def hidden(role, name="", *inner, **more):
    return node(role, name, *inner, states=(), **more)


def field(path=None, name=""):
    return node("text", name, path=path, states=("showing", "editable"))


def wizard():
    """Three steps on top of one another, the first in view."""
    return node(
        "frame", "Report", node("label", "Report a damage"),
        node("layered pane", "", node(
            "panel", "", node("label", "Your policy"),
            node("label", "Policy number"), field(),
            node("label", "Surname"), field()),
            hidden("panel", "", hidden("label", "What happened?"),
                   hidden("combo box", "", path="kind"),
                   hidden("label", "Were you there?"),
                   hidden("radio button", "Yes"), hidden("radio button", "No"),
                   hidden("check box", "The police was there")),
            hidden("panel", "", hidden("label", "Check"),
                   hidden("check box", "Everything is true"))),
        node("button", "&Next"), node("button", "Cancel"))


class InsideTests(unittest.TestCase):
    def test_the_steps_that_are_not_in_view(self):
        tree = Tree({"kind": ["Please choose", "Water", "Fire"]},
                    {"kind": "Kind of damage"})
        book = qh_pages.Pages()
        self.assertEqual(qh_inside.learn(book, tree, wizard()), 3)
        told = book.tell(book.find(qh_inside.qh_page.Page(
            [c for c, _ in qh_inside.parts(tree, wizard())[0].controls])))
        for words in ("Policy number; Surname", "[Next]",
                      "Kind of damage (Please choose / Water / Fire)",
                      "Were you there?: Yes / No", "[ ] The police was there",
                      "[ ] Everything is true"):
            self.assertIn(words, told)

    def test_tabs_and_the_way_between_them(self):
        def tabs(shown):
            make = [node if i == shown else hidden for i in range(3)]
            return node("frame", "Router", node(
                "page tab list", "",
                make[0]("page tab", "Wi-Fi", make[0]("label", "Name"),
                        field()),
                make[1]("page tab", "Guests", make[1](
                    "check box", "Let guests in")),
                make[2]("page tab", "System", make[2]("label", "Time zone"),
                        make[2]("combo box", "", path="zone"))))
        book = qh_pages.Pages()
        qh_inside.learn(book, Tree(), tabs(0))
        at = next(n for n in range(len(book.pages)) if book.has(n, ["Name"]))
        self.assertEqual(book.way(at, lambda n: book.has(n, ["Time zone"])),
                         ["System"])
        self.assertEqual(book.way(at, lambda n: book.has(
            n, ["Let guests in"])), ["Guests"])

    def test_pages_named_by_a_list_at_the_side(self):
        top = node("frame", "Settings", node("list", "", node(
            "list item", "General"), node("list item", "Privacy")), node(
                "layered pane", "", node("panel", "", node(
                    "check box", "Dark theme")), hidden("panel", "", hidden(
                        "check box", "Send reports"))))
        self.assertEqual([p.name for p in qh_inside.parts(Tree(), top)],
                         ["General", "Privacy"])

    def test_a_plain_window_is_one_page(self):
        top = node("frame", "Note", node("menu bar", "", node("menu", "File")),
                   node("label", "Title"), field(), node("button", "Save"))
        got = qh_inside.parts(Tree(), top)
        self.assertEqual([[c.label for c, _ in p.controls] for p in got],
                         [["Title", "Save"]])

    def test_options_are_asked_for_once_and_only_when_closed(self):
        tree = Tree({"kind": ["Water"]})
        qh_inside.parts(tree, wizard())
        self.assertEqual(tree.asked, 1)
        qh_inside.parts(tree, node("frame", "x", node("label", "Title"),
                                   field()))
        self.assertEqual(tree.asked, 1)


if __name__ == "__main__":
    unittest.main()
