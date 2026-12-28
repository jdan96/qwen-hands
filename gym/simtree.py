"""The accessibility tree of the app on the pretend desktop, in the same form
as qh_tree reads it from the bus: Qt makes both from the same objects. Only
when SIM_TREE=1: without it the pretend desktop is a program that tells
nothing."""

import qh_tree

ROLES = {
    "StaticText": "label", "EditableText": "text", "SpinBox": "spin button",
    "ComboBox": "combo box", "CheckBox": "check box",
    "RadioButton": "radio button", "Button": "button", "Grouping": "panel",
    "LayeredPane": "layered pane", "PageTab": "page tab",
    "PageTabList": "page tab list", "List": "list", "ListItem": "list item",
    "Client": "filler", "Window": "frame", "Dialog": "dialog",
    "MenuBar": "menu bar", "MenuItem": "menu item", "PopupMenu": "popup menu",
    "Table": "table", "Cell": "table cell", "Tree": "tree",
    "TreeItem": "tree item", "ScrollBar": "scroll bar", "Pane": "panel",
    "Slider": "slider", "Heading": "heading", "AlertMessage": "alert",
    "ToolBar": "tool bar", "StatusBar": "status bar", "Splitter":
    "split pane", "Switch": "switch"}


class Tree:
    """desk: the simdesk.Desk; its ask() runs a function in Qt's thread."""

    def __init__(self, desk):
        self.desk = desk

    def window(self, pid, most=qh_tree.MOST, seconds=None):
        return self.desk.ask(lambda: self._window(most))

    def _window(self, most):
        from PySide6 import QtGui, QtWidgets
        app, ask = QtWidgets.QApplication, QtGui.QAccessible
        names = {getattr(ask.Role, k, None): v for k, v in ROLES.items()}
        tops = [w for w in app.topLevelWidgets() if w.isVisible()]
        top = app.activePopupWidget() or app.activeModalWidget() or \
            app.activeWindow() or (tops[-1] if tops else None)
        left = [most]

        def node(it, path):
            n = qh_tree.Node("sim", path)
            left[0] -= 1
            state = it.state()
            n.role = names.get(it.role(), "unknown")
            if n.role == "text" and state.passwordEdit:
                n.role = "password text"
            n.name = it.text(ask.Text.Name) or (it.text(
                ask.Text.Value) if n.role == "combo box" else "")
            n.states = {"sensitive"} if not state.disabled else set()
            for name, on in (("showing", not state.invisible and
                              not state.offscreen),
                             ("checked", state.checked),
                             ("selected", state.selected),
                             ("editable", state.editable or n.role in (
                                 "text", "password text") and
                              not state.readOnly),
                             ("active", state.active)):
                if on:
                    n.states.add(name)
            shut = n.role in qh_tree.SHUT and "showing" not in n.states
            for i in range(0 if shut else it.childCount()):
                inner = it.child(i)
                if inner is not None and inner.isValid() and left[0] > 0:
                    n.inner.append(node(inner, "%s/%d" % (path, i)))
            return n
        found = top and ask.queryAccessibleInterface(top)
        return node(found, "") if found else None

    def unfold(self, nodes, most):
        def work():
            from PySide6 import QtGui, QtWidgets
            ask = QtGui.QAccessible
            boxes = [w for t in QtWidgets.QApplication.topLevelWidgets()
                     for w in t.findChildren(QtWidgets.QComboBox)]
            for n in nodes:  # the same one: the label and the value fit
                fit = [b for b in boxes if n.name in (
                    b.currentText(), ask.queryAccessibleInterface(b).text(
                        ask.Text.Name)) and not b.isVisible()]
                for b in fit[:1]:
                    boxes.remove(b)
                    n.inner = []
                    for i in range(min(most, b.count())):
                        item = qh_tree.Node("sim", "%s/%d" % (n.path, i))
                        item.role, item.name = "list item", b.itemText(i)
                        n.inner.append(item)
        self.desk.ask(work)

    def labelled(self, nodes):
        return {}

    def place(self, node):
        return None
