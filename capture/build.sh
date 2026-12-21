#!/bin/sh
# builds the capture helpers:
#   qh-capture  niri, Sway, Hyprland (gcc, wayland-scanner, wayland-client)
#   qh-kwin     KDE Plasma           (gcc, libsystemd)
# build.sh [wlr|kwin]: only that one; default both.
set -e
cd "$(dirname "$0")"
if [ "${1:-wlr}" = wlr ]; then
    X=proto/wlr-screencopy-unstable-v1.xml
    wayland-scanner client-header $X wlr-screencopy-unstable-v1-client-protocol.h
    wayland-scanner private-code $X wlr-screencopy-unstable-v1-protocol.c
    gcc -O3 -march=native -Wall -o qh-capture qh-capture.c wlr-screencopy-unstable-v1-protocol.c $(pkg-config --cflags --libs wayland-client)
fi
if [ "${1:-kwin}" = kwin ]; then
    gcc -O3 -march=native -Wall -o qh-kwin qh-kwin.c $(pkg-config --cflags --libs libsystemd)
fi
