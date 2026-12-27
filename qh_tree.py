"""The accessibility tree, fast: all questions about one level go out
together, instead of one after the other (a window of 200 parts needs about
800 answers). Gives the nodes that qh_read.read() wants."""

import os

import qh_read

A11Y = "org.a11y.atspi."
ROOT = "/org/a11y/atspi/accessible/root"
# numbers of AT-SPI states
STATES = {"active": 1, "checked": 4, "expanded": 10, "modal": 16,
          "pressed": 20, "selected": 23, "sensitive": 24, "showing": 25}
MOST, DEEP, ANSWER_MS = 3000, 60, 1500
SHUT = {"menu", "popup menu", "combo box"}  # nothing in there shows then


class Node:
    __slots__ = ("bus", "path", "role", "name", "states", "inner", "cut")

    def __init__(self, bus, path):
        self.bus, self.path = bus, path
        self.role = self.name = ""
        self.states, self.inner, self.cut = set(), [], False

    def children(self, most):
        if self.cut:
            raise ValueError("not read")  # qh_read notes it as unread
        return self.inner[:most], len(self.inner) > most


class Tree:
    def __init__(self, address=None):
        import gi
        gi.require_version("Gio", "2.0")
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
        self.Atspi, self.roles = Atspi, {}
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        address = address or os.environ.get("AT_SPI_BUS_ADDRESS")
        if not address:
            session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            address = session.call_sync(
                "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress",
                None, None, 0, 2000, None).unpack()[0]
        # its own queue of answers: the caller may have a main loop
        self.context = GLib.MainContext.new()
        self.context.push_thread_default()
        try:
            self.con = Gio.DBusConnection.new_for_address_sync(
                address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT |
                Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        finally:
            self.context.pop_thread_default()

    def ask(self, questions):
        """The answers to [(bus, path, interface, method, arguments)], sent
        together; None for one that failed."""
        out, left = [None] * len(questions), [len(questions)]

        def answered(con, result, i):
            try:
                out[i] = con.call_finish(result).unpack()
            except self.GLib.Error:
                pass
            left[0] -= 1
        self.context.push_thread_default()
        try:
            for i, (bus, path, face, method, args) in enumerate(questions):
                self.con.call(bus, path, face, method, args, None,
                              self.Gio.DBusCallFlags.NO_AUTO_START, ANSWER_MS,
                              None, answered, i)
            while left[0]:
                self.context.iteration(True)
        finally:
            self.context.pop_thread_default()
        return out

    def role(self, number):
        """Its name. The programs' own names for one role differ (GetRoleName:
        "button menu", "push button menu"), the numbers do not."""
        if number not in self.roles:
            try:
                name = self.Atspi.role_get_name(self.Atspi.Role(number)) or ""
            except (ValueError, TypeError):
                name = "role %d" % number
            self.roles[number] = qh_read.NAMES.get(name, name)
        return self.roles[number]

    def _fill(self, nodes, deeper=True):
        """Role, name, states and children of all these nodes."""
        name = self.GLib.Variant("(ss)", (A11Y + "Accessible", "Name"))
        q = []
        for n in nodes:
            q += [(n.bus, n.path, A11Y + "Accessible", "GetRole", None),
                  (n.bus, n.path, A11Y + "Accessible", "GetState", None),
                  (n.bus, n.path, "org.freedesktop.DBus.Properties", "Get",
                   name),
                  (n.bus, n.path, A11Y + "Accessible", "GetChildren", None)]
        got = self.ask(q)
        for i, n in enumerate(nodes):
            role, state, name, inner = got[4 * i:4 * i + 4]
            if role is None or state is None or inner is None:
                n.cut = True
                continue
            n.role = self.role(role[0])
            n.name = str(name[0]) if name else ""
            bits = state[0][0] | (state[0][1] << 32 if len(state[0]) > 1
                                  else 0)
            n.states = {s for s, b in STATES.items() if bits >> b & 1}
            if deeper and not (n.role in SHUT and "showing" not in n.states):
                n.inner = [Node(b, p) for b, p in inner[0]
                           if not p.endswith("/null")]

    def apps(self):
        """{process id: Node of the app}"""
        root = Node("org.a11y.atspi.Registry", ROOT)
        got = self.ask([(root.bus, root.path, A11Y + "Accessible",
                         "GetChildren", None)])[0]
        found = [Node(b, p) for b, p in (got[0] if got else ())]
        pids = self.ask([("org.freedesktop.DBus", "/org/freedesktop/DBus",
                          "org.freedesktop.DBus", "GetConnectionUnixProcessID",
                          self.GLib.Variant("(s)", (n.bus,))) for n in found])
        return {pid[0]: n for pid, n in zip(pids, found) if pid}

    def window(self, pid):
        """The window of this process to read, with all that is in it; None
        when it has none (yet)."""
        app = self.apps().get(pid)
        if app is None:
            return None
        self._fill([app])
        self._fill(app.inner)
        top = qh_read.window_of(app)
        if top is None:
            return None
        level, count = top.inner, 1
        for _ in range(DEEP):
            if not level:
                break
            count += len(level)
            if count > MOST:
                for n in level:
                    n.cut = True
                break
            self._fill(level)
            level = [c for n in level for c in n.inner]
        else:
            for n in level:
                n.cut = True
        return top

    def place(self, node):
        """(x, y, w, h) in the window, or None."""
        got = self.ask([(node.bus, node.path, A11Y + "Component",
                         "GetExtents", self.GLib.Variant("(u)", (1,)))])[0]
        return got[0] if got and got[0][2] > 1 and got[0][3] > 1 else None


def find(top, control):
    """The nodes that are this control, (role, words, box) as in a Reading;
    its box is not compared: the caller wants exactly one in the window."""
    import qh_views
    out, todo = [], [top]
    while todo:
        n = todo.pop()
        if n.role == control[0] and "showing" in n.states and \
                qh_views.plain(n.name) == control[1]:
            out.append(n)
        todo += n.inner
    return out
