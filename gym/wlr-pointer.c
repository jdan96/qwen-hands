/* wlr-pointer: drive a virtual pointer on a wlroots compositor (sway), for the
 * hidden practice desktop. It never touches the real mouse: the device exists
 * only inside the compositor this program connects to (WAYLAND_DISPLAY).
 *
 * usage: wlr-pointer WIDTH HEIGHT CMD...
 *   move X Y          absolute move, in pixels of a WIDTHxHEIGHT output
 *   down|up [BUTTON]  press or release (left, right, middle; default left)
 *   click [BUTTON]    press and release
 *   scroll N          vertical wheel steps (positive = down)
 *   sleep MS
 * Several commands run in one connection:
 *   wlr-pointer 1280 800 move 435 260 click sleep 50 move 10 10
 */
#include <linux/input-event-codes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include "wlr-virtual-pointer-unstable-v1-client-protocol.h"

static struct zwlr_virtual_pointer_manager_v1 *manager;
static struct wl_seat *seat;

static void global(void *data, struct wl_registry *reg, uint32_t name,
                   const char *iface, uint32_t version) {
    if (strcmp(iface, zwlr_virtual_pointer_manager_v1_interface.name) == 0)
        manager = wl_registry_bind(reg, name,
                                   &zwlr_virtual_pointer_manager_v1_interface, 1);
    else if (strcmp(iface, wl_seat_interface.name) == 0 && !seat)
        seat = wl_registry_bind(reg, name, &wl_seat_interface, 1);
}
static void global_remove(void *d, struct wl_registry *r, uint32_t n) {}
static const struct wl_registry_listener listener = {global, global_remove};

static uint32_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

static uint32_t button_code(const char *s) {
    if (s && strcmp(s, "right") == 0) return BTN_RIGHT;
    if (s && strcmp(s, "middle") == 0) return BTN_MIDDLE;
    return BTN_LEFT;
}

static int is_button(const char *s) {
    return s && (!strcmp(s, "left") || !strcmp(s, "right") || !strcmp(s, "middle"));
}

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: wlr-pointer WIDTH HEIGHT CMD...\n");
        return 2;
    }
    uint32_t w = (uint32_t)atoi(argv[1]), h = (uint32_t)atoi(argv[2]);
    struct wl_display *display = wl_display_connect(NULL);
    if (!display) {
        fprintf(stderr, "wlr-pointer: cannot connect to WAYLAND_DISPLAY\n");
        return 1;
    }
    struct wl_registry *reg = wl_display_get_registry(display);
    wl_registry_add_listener(reg, &listener, NULL);
    wl_display_roundtrip(display);
    if (!manager) {
        fprintf(stderr, "wlr-pointer: compositor lacks zwlr_virtual_pointer_manager_v1\n");
        return 1;
    }
    struct zwlr_virtual_pointer_v1 *ptr =
        zwlr_virtual_pointer_manager_v1_create_virtual_pointer(manager, seat);
    wl_display_roundtrip(display);

    for (int i = 3; i < argc; i++) {
        const char *cmd = argv[i];
        if (!strcmp(cmd, "move") && i + 2 < argc) {
            uint32_t x = (uint32_t)atoi(argv[i + 1]), y = (uint32_t)atoi(argv[i + 2]);
            zwlr_virtual_pointer_v1_motion_absolute(ptr, now_ms(), x, y, w, h);
            zwlr_virtual_pointer_v1_frame(ptr);
            i += 2;
        } else if (!strcmp(cmd, "down") || !strcmp(cmd, "up") || !strcmp(cmd, "click")) {
            const char *b = (i + 1 < argc && is_button(argv[i + 1])) ? argv[++i] : NULL;
            uint32_t code = button_code(b);
            if (strcmp(cmd, "up") != 0) {
                zwlr_virtual_pointer_v1_button(ptr, now_ms(), code,
                                               WL_POINTER_BUTTON_STATE_PRESSED);
                zwlr_virtual_pointer_v1_frame(ptr);
            }
            if (strcmp(cmd, "down") != 0) {
                if (!strcmp(cmd, "click")) {
                    wl_display_roundtrip(display);
                    usleep(20000);
                }
                zwlr_virtual_pointer_v1_button(ptr, now_ms(), code,
                                               WL_POINTER_BUTTON_STATE_RELEASED);
                zwlr_virtual_pointer_v1_frame(ptr);
            }
        } else if (!strcmp(cmd, "scroll") && i + 1 < argc) {
            int n = atoi(argv[++i]);
            zwlr_virtual_pointer_v1_axis_source(ptr, WL_POINTER_AXIS_SOURCE_WHEEL);
            zwlr_virtual_pointer_v1_axis_discrete(ptr, now_ms(),
                WL_POINTER_AXIS_VERTICAL_SCROLL, wl_fixed_from_int(15 * n), n);
            zwlr_virtual_pointer_v1_frame(ptr);
        } else if (!strcmp(cmd, "sleep") && i + 1 < argc) {
            wl_display_roundtrip(display);
            usleep((useconds_t)atoi(argv[++i]) * 1000);
        } else {
            fprintf(stderr, "wlr-pointer: bad command '%s'\n", cmd);
            return 2;
        }
        wl_display_roundtrip(display);
    }
    zwlr_virtual_pointer_v1_destroy(ptr);
    wl_display_roundtrip(display);
    wl_display_disconnect(display);
    return 0;
}
