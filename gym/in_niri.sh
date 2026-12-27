#!/bin/sh
# Runs a command in a niri of its own, a window of the hidden desktop, for what
# only niri does. Its settings are the few lines below, not the user's.
#     python3 qh_hidden.py gym/in_niri.sh python3 gym/voice_where.py
# The mouse and keyboard of the hidden desktop belong to the sway around it:
# start qh-seat with WAYLAND_DISPLAY=$OUTER_DISPLAY.
[ -n "$QWEN_HANDS_SEAT" ] || { echo "only on the hidden desktop" >&2; exit 1; }
cat > "$XDG_RUNTIME_DIR/niri.kdl" <<'KDL'
layout { gaps 0; focus-ring { off; }; border { off; }; }
animations { off; }
hotkey-overlay { skip-at-startup; }
prefer-no-csd
window-rule { open-maximized true; }
KDL
export OUTER_DISPLAY="$WAYLAND_DISPLAY"
mesa=/usr/share/glvnd/egl_vendor.d/50_mesa.json
[ -e $mesa ] && export __EGL_VENDOR_LIBRARY_FILENAMES=$mesa
LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=2 niri -c "$XDG_RUNTIME_DIR/niri.kdl" \
    > "$XDG_RUNTIME_DIR/niri.log" 2>&1 &
niri=$!
unset __EGL_VENDOR_LIBRARY_FILENAMES
n=0
while [ $n -lt 100 ]; do
    for f in "$XDG_RUNTIME_DIR"/niri.wayland-*.sock; do
        [ -S "$f" ] && NIRI_SOCKET=$f
    done
    [ -n "$NIRI_SOCKET" ] && break
    sleep 0.1
    n=$((n + 1))
done
[ -n "$NIRI_SOCKET" ] || { cat "$XDG_RUNTIME_DIR/niri.log" >&2; exit 1; }
WAYLAND_DISPLAY=${NIRI_SOCKET##*/niri.}
export NIRI_SOCKET WAYLAND_DISPLAY="${WAYLAND_DISPLAY%%.*}"
sleep 1
"$@"
code=$?
kill $niri
wait $niri 2>/dev/null
exit $code
