"""Prepared functions: action lists with blanks, so that a model that does a
similar task again sends a name and the values, not every step once more.

A function is {"name", "about", "inputs": [names], "actions": [...]}, its
actions being those of run_actions. "{city}" anywhere in them is the blank for
the input "city". Nothing here acts; it turns calls into actions.
"""

import json
import os
import re

NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
BLANK = re.compile(r"\{([a-z][a-z0-9_]{0,39})\}")
PLACES = ("points", "x", "y", "x1", "y1", "x2", "y2", "mark")
MAX_FUNCTIONS = 60
MAX_ACTIONS = 100


def blanks(value):
    """The names of all blanks in a value."""
    if isinstance(value, str):
        return set(BLANK.findall(value))
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return set().union(*map(blanks, value)) if value else set()
    return set()


def fill(value, given):
    """The value with its blanks filled in. A text that is only a blank
    becomes what was given, also a number or a list."""
    if isinstance(value, str):
        whole = BLANK.fullmatch(value)
        if whole:
            return given[whole[1]]
        return BLANK.sub(lambda m: str(given[m[1]]), value)
    if isinstance(value, dict):
        return {k: fill(v, given) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, given) for v in value]
    return value


def checked(function):
    """The function in its clean form; ValueError says what is wrong."""
    if not isinstance(function, dict):
        raise ValueError("a function must be an object")
    name, actions = function.get("name"), function.get("actions")
    inputs = function.get("inputs") or []
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("a function's name is 1-40 characters of a-z, 0-9 "
                         "or _, beginning with a letter")
    if not isinstance(actions, list) or not actions or not all(
            isinstance(a, dict) and isinstance(a.get("tool"), str)
            for a in actions):
        raise ValueError("%s: actions must be a list as in run_actions" % name)
    if not isinstance(inputs, list) or not all(
            isinstance(i, str) and NAME.fullmatch(i) for i in inputs):
        raise ValueError("%s: inputs must be a list of names" % name)
    for action in actions:
        args = action.get("args") or {}
        if any(isinstance(args, dict) and name_ in args and
               not blanks(args[name_]) for name_ in PLACES):
            raise ValueError(
                "%s: a place in pixels is only right for one picture: name "
                "what to click by its words (text, field, near)" % name)
    missing = blanks(actions) - set(inputs)
    if missing:
        raise ValueError("%s: no input for the blank %s" % (
            name, ", ".join(sorted(missing))))
    return {"name": name, "about": str(function.get("about") or "")[:160],
            "inputs": inputs, "actions": actions}


def load(path):
    """{name: function} from a file; what is not right is left out."""
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError, TypeError):
        return {}
    out = {}
    for function in saved if isinstance(saved, list) else ():
        try:
            function = checked(function)
        except ValueError:
            continue
        out[function["name"]] = function
    return dict(list(out.items())[:MAX_FUNCTIONS])


def save(path, functions):
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    new = "%s.%d" % (path, os.getpid())
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
                   "w", encoding="utf-8") as f:
        json.dump(list(functions.values()), f, ensure_ascii=False)
    os.replace(new, path)


def described(functions):
    """One line per function, for the tool's description."""
    return "\n".join("%s(%s)%s" % (
        f["name"], ", ".join(f["inputs"]),
        ": " + " ".join(f["about"].split()) if f["about"] else "")
        for f in functions.values())


def expand(calls, functions):
    """The actions of [["name", {values}], ...]; ValueError before anything
    runs when a name or a value is wrong. {"tool": ...} entries, as in
    run_actions, may stand between the calls."""
    if not isinstance(calls, list) or not calls:
        raise ValueError('calls must be a list of ["name", {values}]')
    out = []
    for i, call in enumerate(calls, 1):
        if isinstance(call, dict) and isinstance(call.get("tool"), str):
            out.append(call)
            continue
        if not isinstance(call, list) or not 1 <= len(call) <= 2 or \
                not isinstance(call[0], str) or \
                not isinstance(call[1] if len(call) > 1 else {}, dict):
            raise ValueError('call %d must be ["name", {values}]' % i)
        function = functions.get(call[0])
        if function is None:
            raise ValueError("call %d: no function %r; there are: %s" % (
                i, call[0], ", ".join(functions) or "none"))
        given = call[1] if len(call) > 1 else {}
        wrong = set(given) ^ set(function["inputs"])
        if wrong:
            raise ValueError("call %d: %s takes (%s)" % (
                i, call[0], ", ".join(function["inputs"])))
        out += fill(function["actions"], given)
    if len(out) > MAX_ACTIONS:
        raise ValueError("that is %d actions; at most %d in one call" % (
            len(out), MAX_ACTIONS))
    return out
