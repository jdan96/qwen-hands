#!/bin/bash
# Sets up qwen-hands on Arch-based systems (CachyOS, Arch, EndeavourOS...)
# and on a Mac (there it only writes inside this folder).
# It shows what it will do and asks once. Run it as your normal user.
#   ./install.sh          set up, then check
#   ./install.sh --check  only check (nothing is changed)
#   ./install.sh --remove undo what it set up outside this folder
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
HERE=$PWD
ME=$(id -un)
RULE=/etc/udev/rules.d/60-qwen-hands.rules
MODULE=/etc/modules-load.d/qwen-hands.conf
KWIN_APP=${XDG_DATA_HOME:-$HOME/.local/share}/applications/qwen-hands-kwin.desktop
MAC=; PY=/usr/bin/python3; SHOWN=/usr/bin/python3
if [ "$(uname)" = Darwin ]; then MAC=1; PY=$HERE/.venv/bin/python; SHOWN="\"$PY\""; fi

next_steps() {
    cat <<DONE

Next:
 1. Tell your AI app about it (once):
      Claude Code:  claude mcp add --scope user qwen-hands -- $SHOWN "$HERE/qwen_hands.py"
      Qwen Code:    qwen mcp add --scope user qwen-hands $SHOWN "$HERE/qwen_hands.py"
      Codex:        codex mcp add qwen-hands -- $SHOWN "$HERE/qwen_hands.py"
 2. Open it and ask:  Use qwen-hands to list my open windows.
 3. Press Esc twice to stop it. Move the mouse and it waits. Without the
    banner, as on a Mac, moving the mouse stops it too: when your app asks
    whether it may use a tool, answer with the keyboard there.
To test your mouse and the stop first (the pointer moves for 3 seconds):
      $SHOWN check.py --mouse
DONE
}

check() {
    if "$PY" check.py; then next_steps; return 0; fi
    if [ -n "$MAC" ]; then
        echo "Missing permissions? This lets macOS ask for them:"
        echo "  .venv/bin/python check.py --ask"
        echo "Then quit this app completely (Cmd+Q), open it again and run ./install.sh --check"
    fi
    return 1
}

case "${1:-}" in
    "") ;;
    --check) check; exit ;;
    --remove)
        if [ -z "$MAC" ]; then
            echo "This removes $RULE, $MODULE and $KWIN_APP."
            read -rp "Continue? [y/N] " answer
            [[ $answer == [yY]* ]] || exit 0
            sudo rm -f "$RULE" "$MODULE"
            sudo udevadm control --reload
            # the rule is gone, but not the access it gave
            sudo setfacl -x "u:$(id -un)" /dev/uinput 2>/dev/null || echo "Restart to finish."
            rm -f "$KWIN_APP"
            echo "Were you added to the 'input' group only for this? Then also run:"
            echo "  sudo gpasswd -d $ME input"
        fi
        echo "Now remove it from your AI app (Claude Code: claude mcp remove --scope user qwen-hands)"
        echo "and delete $HERE"
        echo "Programs the AI saved are in $HOME/.local/share/qwen-hands"
        exit ;;
    *) echo "usage: ./install.sh [--check | --remove]"; exit 2 ;;
esac

if [ -n "$MAC" ]; then
    xcrun --find swiftc >/dev/null || { echo "First run: xcode-select --install"; exit 1; }
    [ -x .venv/bin/python ] || python3 -m venv .venv
    .venv/bin/python -m pip install --quiet --disable-pip-version-check pillow numpy
    sh capture/build.sh
    check || true
    exit
fi
[ "$(id -u)" = 0 ] && { echo "Run this as your normal user, not root."; exit 1; }

case "${XDG_CURRENT_DESKTOP:-}" in
    *KDE*) KIND=kwin
        case "$HERE" in *" "*)
            echo "KDE cannot allow the screen helper in a folder with a space in its name."
            echo "Move this folder, then run ./install.sh again."; exit 1 ;;
        esac ;;
    *) KIND=wlr
        case "${XDG_CURRENT_DESKTOP:-}" in *GNOME*)
            echo "GNOME is not supported yet: no window list and no popup there."
            read -rp "Go on anyway? [y/N] " answer
            [[ $answer == [yY]* ]] || exit 0 ;;
        esac ;;
esac
PKGS=(python python-evdev python-pillow python-numpy python-gobject at-spi2-core
      bubblewrap libxkbcommon gcc pkgconf qt6-declarative layer-shell-qt
      tesseract tesseract-data-eng)
if [ $KIND = kwin ]; then PKGS+=(spectacle systemd-libs); else PKGS+=(grim wtype wayland wl-clipboard); fi
if [ "${XDG_SESSION_TYPE:-}" = x11 ]; then PKGS+=(xdotool); fi
case "${XDG_CURRENT_DESKTOP:-}" in *GNOME*) PKGS+=(gnome-screenshot) ;; esac

if ! command -v pacman >/dev/null; then
    echo "This installer only knows pacman. Install your distro's versions of:"
    echo "  ${PKGS[*]}"
    echo "then run it again with SKIP_PACKAGES=1."
    [ -n "${SKIP_PACKAGES:-}" ] || exit 1
fi

echo "This will:"
[ -n "${SKIP_PACKAGES:-}" ] || echo "  - install missing packages: ${PKGS[*]}"
echo "  - let the logged-in user create a virtual mouse and keyboard ($RULE)"
echo "  - add $ME to the 'input' group, so qwen-hands sees you take over."
echo "    Every program you run can then read your keyboard and mouse directly."
echo "  - build the fast screen-capture helper in $HERE/capture"
[ $KIND = kwin ] && echo "  - tell KDE that this helper may take screenshots"
read -rp "Continue? [y/N] " answer
[[ $answer == [yY]* ]] || exit 0

if [ -z "${SKIP_PACKAGES:-}" ]; then 
    sudo pacman -S --needed "${PKGS[@]}" || {
        echo "Did a download fail with 404? Run 'sudo pacman -Syu', then this again."
        exit 1
    }
fi

sudo tee "$RULE" >/dev/null <<'RULES'
KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
RULES
echo uinput | sudo tee "$MODULE" >/dev/null
sudo modprobe uinput
sudo udevadm control --reload
sudo udevadm trigger --name-match=uinput || true
RELOGIN=
in_input() { id -nG "$@" | tr ' ' '\n' | grep -qx input; }
in_input "$ME" || sudo usermod -aG input "$ME"
in_input || RELOGIN=1

sh capture/build.sh $KIND
if [ $KIND = kwin ]; then
    mkdir -p "$(dirname "$KWIN_APP")"
    cat > "$KWIN_APP" <<DESKTOP
[Desktop Entry]
Type=Application
Name=qwen-hands screen helper
Exec=$HERE/capture/qh-kwin
NoDisplay=true
X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2
DESKTOP
    kbuildsycoca6 >/dev/null 2>&1 || true
fi

echo
if [ -n "$RELOGIN" ]; then
    echo "One step left: log out and back in. Then run  ./install.sh --check"
    echo "in this folder: it tells you what to do next."
else
    check || true
fi
