#!/bin/bash
# Sets up qwen-hands on Arch-based systems (CachyOS, Arch, EndeavourOS...)
# and on a Mac (there it only writes inside this folder).
# It shows what it will do and asks once. Run it as your normal user.
#   ./install.sh          set up, then check
#   ./install.sh --check  only check (nothing is changed)
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
HERE=$PWD
if [ "$(uname)" = Darwin ]; then
    if [ "${1:-}" != --check ]; then
        xcrun --find swiftc >/dev/null || { echo "First run: xcode-select --install"; exit 1; }
        [ -x .venv/bin/python ] || python3 -m venv .venv
        .venv/bin/python -m pip install --quiet --disable-pip-version-check pillow numpy
        sh capture/build.sh
    fi
    .venv/bin/python check.py || true
    [ "${1:-}" = --check ] || cat <<DONE

For Claude Code:
  claude mcp add --scope user qwen-hands -- "$HERE/.venv/bin/python" "$HERE/qwen_hands.py"
Let macOS ask for missing permissions:  .venv/bin/python check.py --ask
Test the mouse too (it moves the pointer):  .venv/bin/python check.py --mouse
DONE
    exit
fi
[ "${1:-}" = --check ] && exec python3 check.py
[ "$(id -u)" = 0 ] && { echo "Run this as your normal user, not root."; exit 1; }

case "${XDG_CURRENT_DESKTOP:-}" in
    *KDE*) KIND=kwin ;;
    *) KIND=wlr ;;
esac
PKGS=(python python-evdev python-pillow python-numpy python-gobject at-spi2-core
      bubblewrap libxkbcommon gcc pkgconf qt6-declarative layer-shell-qt)
if [ $KIND = kwin ]; then PKGS+=(spectacle systemd-libs); else PKGS+=(grim wtype wayland); fi

if ! command -v pacman >/dev/null; then
    echo "This installer only knows pacman. Install your distro's versions of:"
    echo "  ${PKGS[*]}"
    echo "then run it again with SKIP_PACKAGES=1."
    [ -n "${SKIP_PACKAGES:-}" ] || exit 1
fi

RULE=/etc/udev/rules.d/60-qwen-hands.rules
echo "This will:"
[ -n "${SKIP_PACKAGES:-}" ] || echo "  - install missing packages: ${PKGS[*]}"
echo "  - let the logged-in user create a virtual mouse and keyboard ($RULE)"
echo "  - add $USER to the 'input' group, so qwen-hands sees you take over."
echo "    Every program you run can then read your keyboard and mouse directly."
echo "  - build the fast screen-capture helper in $HERE/capture"
[ $KIND = kwin ] && echo "  - tell KDE that this helper may take screenshots"
read -rp "Continue? [y/N] " answer
[[ $answer == [yY]* ]] || exit 0

if [ -z "${SKIP_PACKAGES:-}" ]; then sudo pacman -S --needed "${PKGS[@]}"; fi

sudo tee $RULE >/dev/null <<'RULES'
KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
RULES
echo uinput | sudo tee /etc/modules-load.d/qwen-hands.conf >/dev/null
sudo modprobe uinput
sudo udevadm control --reload
sudo udevadm trigger --name-match=uinput || true
RELOGIN=
if ! id -nG "$USER" | grep -qw input; then
    sudo usermod -aG input "$USER"
fi
id -nG | grep -qw input || RELOGIN=1

sh capture/build.sh $KIND
if [ $KIND = kwin ]; then
    APPS=${XDG_DATA_HOME:-$HOME/.local/share}/applications
    mkdir -p "$APPS"
    cat > "$APPS/qwen-hands-kwin.desktop" <<DESKTOP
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
    echo "Almost done: log out and back in, then run:  ./install.sh --check"
else
    python3 check.py || true
fi
cat <<DONE

Add this to your AI client's MCP servers:
  "qwen-hands": { "command": "python3", "args": ["$HERE/qwen_hands.py"] }
For Claude Code:
  claude mcp add qwen-hands -- python3 "$HERE/qwen_hands.py"
To test the mouse too (it moves the pointer):  python3 check.py --mouse
DONE
