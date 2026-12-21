#!/bin/sh
# builds capture/qh-capture (needs gcc, wayland-scanner, wayland-client headers)
set -e
cd "$(dirname "$0")"
X=proto/wlr-screencopy-unstable-v1.xml
wayland-scanner client-header $X wlr-screencopy-unstable-v1-client-protocol.h
wayland-scanner private-code $X wlr-screencopy-unstable-v1-protocol.c
gcc -O3 -march=native -Wall -o qh-capture qh-capture.c wlr-screencopy-unstable-v1-protocol.c $(pkg-config --cflags --libs wayland-client)
