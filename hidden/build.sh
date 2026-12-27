#!/bin/sh
# builds hidden/qh-seat (gcc, wayland-scanner, wayland-client, xkbcommon) and
# hidden/qh-window, the window that shows a hidden desktop (also wayland-egl,
# egl, glesv2, gbm, pangocairo, fontconfig); the first works without the second
set -e
cd "$(dirname "$0")"
code() {
    for p in "$@"; do
        wayland-scanner client-header proto/$p.xml $p-client-protocol.h
        wayland-scanner private-code proto/$p.xml $p-protocol.c
        echo $p-protocol.c
    done
}
gcc -O2 -Wall -o qh-seat qh-seat.c \
    $(code virtual-keyboard-unstable-v1 wlr-virtual-pointer-unstable-v1) \
    $(pkg-config --cflags --libs wayland-client xkbcommon)
libraries="wayland-client wayland-egl egl glesv2 gbm pangocairo fontconfig xkbcommon"
if ! pkg-config --exists $libraries; then
    echo "qh-window is not built: it needs the headers of $libraries" >&2
    exit 0
fi
gcc -O2 -Wall -o qh-window qh-window.c \
    $(code virtual-keyboard-unstable-v1 wlr-virtual-pointer-unstable-v1 xdg-shell \
        linux-dmabuf-v1 viewporter fractional-scale-v1 cursor-shape-v1 tablet-v2 \
        xdg-decoration-unstable-v1 ext-image-copy-capture-v1 \
        ext-image-capture-source-v1 ext-foreign-toplevel-list-v1 \
        relative-pointer-unstable-v1 pointer-constraints-unstable-v1) \
    $(pkg-config --cflags --libs $libraries) -lm
