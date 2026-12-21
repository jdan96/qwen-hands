#!/bin/sh
# builds gym/wlr-pointer (needs gcc, wayland-scanner, wayland-client headers)
set -e
cd "$(dirname "$0")"
X=proto/wlr-virtual-pointer-unstable-v1.xml
wayland-scanner client-header $X wlr-virtual-pointer-unstable-v1-client-protocol.h
wayland-scanner private-code $X wlr-virtual-pointer-unstable-v1-protocol.c
gcc -O2 -Wall -o wlr-pointer wlr-pointer.c wlr-virtual-pointer-unstable-v1-protocol.c $(pkg-config --cflags --libs wayland-client)
