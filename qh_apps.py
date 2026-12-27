"""Installed programs by the name a person or a model would call them: from
the menu entries (.desktop files), also those of Flatpak and Snap."""

import glob
import os
import shlex

from qh_text import plain


def folders(env=os.environ):
    home = env.get("HOME") or os.path.expanduser("~")
    data = env.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    out = [data] + (env.get("XDG_DATA_DIRS") or
                    "/usr/local/share:/usr/share").split(":") + [
        os.path.join(env.get("FLATPAK_USER_DIR") or os.path.join(
            home, ".local", "share", "flatpak"), "exports", "share"),
        "/var/lib/flatpak/exports/share", "/var/lib/snapd/desktop"]
    return [os.path.join(d, "applications") for d in dict.fromkeys(out) if d]


def entries(where=None):
    """{id: (name, argv)}; the first folder that has an id counts."""
    out = {}
    for folder in where or folders():
        for path in sorted(glob.glob(os.path.join(folder, "*.desktop"))):
            ident = os.path.basename(path)[:-8]
            if ident in out:
                continue
            fields, here = {}, False
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if line.startswith("["):
                            here = line.strip() == "[Desktop Entry]"
                        elif here and "=" in line:
                            k, _, v = line.partition("=")
                            fields.setdefault(k.strip(), v.strip())
                argv = [a for a in shlex.split(fields.get("Exec", ""))
                        if not (len(a) == 2 and a[0] == "%") and
                        a not in ("@@", "@@u")]
            except (OSError, ValueError):
                continue
            out[ident] = None if not argv or "true" in (
                fields.get("Hidden"), fields.get("NoDisplay"),
                fields.get("Terminal")) else (fields.get("Name", ident), argv)
    return {k: v for k, v in out.items() if v}


def find(wanted, known=None):
    """[(name, argv)] of the programs called so: the name in the menu, or the
    end of the id ("gnome-mines" is org.gnome.Mines)."""
    want, known = plain(wanted), entries() if known is None else known
    if len(want) < 2:
        return []
    exact = [v for v in known.values() if plain(v[0]) == want]
    if exact:
        return exact
    out = []
    for ident, v in known.items():
        parts = [plain(p) for p in ident.split(".")]
        if any("".join(parts[i:]) == want for i in range(len(parts))):
            out.append(v)
    return out
