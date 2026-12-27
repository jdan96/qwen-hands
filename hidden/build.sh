#!/bin/sh
# builds hidden/qh-seat (gcc, wayland-scanner, wayland-client, xkbcommon)
set -e
cd "$(dirname "$0")"
for p in virtual-keyboard-unstable-v1 wlr-virtual-pointer-unstable-v1; do
    wayland-scanner client-header proto/$p.xml $p-client-protocol.h
    wayland-scanner private-code proto/$p.xml $p-protocol.c
done
gcc -O2 -Wall -o qh-seat qh-seat.c virtual-keyboard-unstable-v1-protocol.c \
    wlr-virtual-pointer-unstable-v1-protocol.c $(pkg-config --cflags --libs wayland-client xkbcommon)
