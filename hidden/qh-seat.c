/* qh-seat: the mouse and keyboard of the hidden desktop. They exist only
 * inside the compositor of WAYLAND_DISPLAY; the user's own are not touched.
 * They live as long as this program: start it before the first app, or apps
 * miss their first events.
 *
 * Reads lines: "m X Y W H" move to X,Y on a W x H screen; "b CODE 0|1" button
 * and "k CODE 0|1" key (evdev numbers); "w N" wheel, up is positive; "s" waits
 * until all of it was handled and answers "ok".
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>
#include "virtual-keyboard-unstable-v1-client-protocol.h"
#include "wlr-virtual-pointer-unstable-v1-client-protocol.h"

static struct zwlr_virtual_pointer_manager_v1 *pointers;
static struct zwp_virtual_keyboard_manager_v1 *keyboards;
static struct wl_seat *seat;

static void global(void *data, struct wl_registry *reg, uint32_t name,
                   const char *iface, uint32_t version) {
    if (!strcmp(iface, zwlr_virtual_pointer_manager_v1_interface.name))
        pointers = wl_registry_bind(reg, name, &zwlr_virtual_pointer_manager_v1_interface, 1);
    else if (!strcmp(iface, zwp_virtual_keyboard_manager_v1_interface.name))
        keyboards = wl_registry_bind(reg, name, &zwp_virtual_keyboard_manager_v1_interface, 1);
    else if (!strcmp(iface, wl_seat_interface.name) && !seat)
        seat = wl_registry_bind(reg, name, &wl_seat_interface, 1);
}
static void gone(void *data, struct wl_registry *reg, uint32_t name) {}
static const struct wl_registry_listener listener = {global, gone};

static uint32_t now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint32_t)(t.tv_sec * 1000 + t.tv_nsec / 1000000);
}

int main(void) {
    struct wl_display *display = wl_display_connect(NULL);
    if (!display)
        return fprintf(stderr, "qh-seat: no WAYLAND_DISPLAY\n"), 1;
    wl_registry_add_listener(wl_display_get_registry(display), &listener, NULL);
    wl_display_roundtrip(display);
    if (!pointers || !keyboards || !seat)
        return fprintf(stderr, "qh-seat: this compositor has no virtual pointer or keyboard\n"), 1;
    struct zwlr_virtual_pointer_v1 *mouse =
        zwlr_virtual_pointer_manager_v1_create_virtual_pointer(pointers, seat);
    struct zwp_virtual_keyboard_v1 *keys =
        zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(keyboards, seat);

    /* the layout of XKB_DEFAULT_LAYOUT, as the compositor's own */
    struct xkb_context *xkb = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    struct xkb_keymap *map = xkb ? xkb_keymap_new_from_names(xkb, NULL, XKB_KEYMAP_COMPILE_NO_FLAGS) : NULL;
    if (!map)
        return fprintf(stderr, "qh-seat: no keymap\n"), 1;
    struct xkb_state *state = xkb_state_new(map);
    char *text = xkb_keymap_get_as_string(map, XKB_KEYMAP_FORMAT_TEXT_V1);
    size_t size = strlen(text) + 1;
    int fd = memfd_create("keymap", MFD_CLOEXEC);
    if (fd < 0 || write(fd, text, size) != (ssize_t)size)
        return fprintf(stderr, "qh-seat: no memory for the keymap\n"), 1;
    zwp_virtual_keyboard_v1_keymap(keys, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, (uint32_t)size);
    zwlr_virtual_pointer_v1_motion_absolute(mouse, now(), 1, 1, 100, 100);
    zwlr_virtual_pointer_v1_frame(mouse);
    if (wl_display_roundtrip(display) < 0)
        return 1;
    puts("ready");
    fflush(stdout);

    char line[128];
    while (fgets(line, sizeof line, stdin)) {
        unsigned x, y, w, h, code, on;
        int n;
        if (sscanf(line, "m %u %u %u %u", &x, &y, &w, &h) == 4) {
            zwlr_virtual_pointer_v1_motion_absolute(mouse, now(), x, y, w, h);
            zwlr_virtual_pointer_v1_frame(mouse);
        } else if (sscanf(line, "b %u %u", &code, &on) == 2) {
            zwlr_virtual_pointer_v1_button(mouse, now(), code, on ? 1 : 0);
            zwlr_virtual_pointer_v1_frame(mouse);
        } else if (sscanf(line, "k %u %u", &code, &on) == 2) {
            zwp_virtual_keyboard_v1_key(keys, now(), code, on ? 1 : 0);
            xkb_state_update_key(state, code + 8, on ? XKB_KEY_DOWN : XKB_KEY_UP);
            zwp_virtual_keyboard_v1_modifiers(keys,
                xkb_state_serialize_mods(state, XKB_STATE_MODS_DEPRESSED),
                xkb_state_serialize_mods(state, XKB_STATE_MODS_LATCHED),
                xkb_state_serialize_mods(state, XKB_STATE_MODS_LOCKED),
                xkb_state_serialize_layout(state, XKB_STATE_LAYOUT_EFFECTIVE));
        } else if (sscanf(line, "w %d", &n) == 1) {
            zwlr_virtual_pointer_v1_axis_source(mouse, WL_POINTER_AXIS_SOURCE_WHEEL);
            zwlr_virtual_pointer_v1_axis_discrete(mouse, now(), WL_POINTER_AXIS_VERTICAL_SCROLL,
                                                  wl_fixed_from_int(-15 * n), -n);
            zwlr_virtual_pointer_v1_frame(mouse);
        } else if (line[0] == 's') {
            if (wl_display_roundtrip(display) < 0)
                break;
            puts("ok");
            fflush(stdout);
        }
        if (wl_display_flush(display) < 0 && wl_display_get_error(display))
            break;
    }
    return 0;
}
