/* qh-window: a window on the user's desktop that shows a hidden desktop live.
 *
 *     qh-window SOCKET TITLE      SOCKET is the hidden desktop's Wayland socket;
 *                                 the window opens on WAYLAND_DISPLAY
 *
 * The pictures stay on the graphics card: the hidden compositor copies what
 * changed into a buffer of this program (ext-image-copy-capture), which is
 * drawn at the size of the window. A picture is asked for only after the last
 * one was drawn, and drawn only when the user's compositor wants one: a window
 * that is out of view costs next to nothing, and the programs in there never
 * wait for it. Without a common graphics card it goes through shared memory.
 *
 * The user only watches, until they press Esc twice: then ("take") the caller
 * makes the hands let go and says "hands 1", and mouse and keyboard work in
 * there, through devices of their own.
 *
 * Reads lines, fields separated by tabs:
 *   title TEXT
 *   line RRGGBB[*] DONE QUIET CLEAR HINT BUTTON   the line above the picture;
 *         * lets the arrow breathe, DONE is 0..1 of the plan or -1
 *   hands 0|1      1: the user's mouse and keyboard work in there
 *   quit           so does the end of the input
 * Writes lines: "shown W H" the first picture is on the screen; "take" Esc
 * twice; "give" the button, or its key; "in" and "out" the user's keys come
 * here, or not any more; "area W H" the room for the picture in the units of
 * their desktop, once it has settled; "close" the user closes the window.
 */
#define _GNU_SOURCE
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <cairo.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <fontconfig/fontconfig.h>
#include <gbm.h>
#include <linux/input-event-codes.h>
#include <math.h>
#include <pango/pangocairo.h>
#include <poll.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include <wayland-egl.h>
#include <xkbcommon/xkbcommon.h>
#include "cursor-shape-v1-client-protocol.h"
#include "ext-image-capture-source-v1-client-protocol.h"
#include "ext-image-copy-capture-v1-client-protocol.h"
#include "fractional-scale-v1-client-protocol.h"
#include "linux-dmabuf-v1-client-protocol.h"
#include "pointer-constraints-unstable-v1-client-protocol.h"
#include "relative-pointer-unstable-v1-client-protocol.h"
#include "viewporter-client-protocol.h"
#include "virtual-keyboard-unstable-v1-client-protocol.h"
#include "wlr-virtual-pointer-unstable-v1-client-protocol.h"
#include "xdg-decoration-unstable-v1-client-protocol.h"
#include "xdg-shell-client-protocol.h"

#define LINE 34            /* height of the line, in the user's units */
#define BLOCK 560          /* ... and the widest its words get */
#define ESC_TWICE 0.5      /* seconds, as everywhere in qwen-hands */
#define SETTLE 0.035       /* the last picture is drawn once more after this */
#define XRGB 0x34325258u   /* DRM_FORMAT_XRGB8888 */
#define ARGB 0x34325241u
#define PICTURES 3
#define AGES 4

struct box { int x1, y1, x2, y2; };

static bool empty(struct box b) { return b.x1 >= b.x2 || b.y1 >= b.y2; }
static struct box both(struct box a, struct box b) {
    if (empty(a)) return b;
    if (empty(b)) return a;
    return (struct box){a.x1 < b.x1 ? a.x1 : b.x1, a.y1 < b.y1 ? a.y1 : b.y1,
                        a.x2 > b.x2 ? a.x2 : b.x2, a.y2 > b.y2 ? a.y2 : b.y2};
}
static struct box within(struct box a, struct box b) {
    return (struct box){a.x1 > b.x1 ? a.x1 : b.x1, a.y1 > b.y1 ? a.y1 : b.y1,
                        a.x2 < b.x2 ? a.x2 : b.x2, a.y2 < b.y2 ? a.y2 : b.y2};
}
static double clamp(double v, double lo, double hi) {
    return v < lo ? lo : v > hi ? hi : v;
}
static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}
static uint32_t now_ms(void) { return (uint32_t)(int64_t)(now() * 1000); }
static void die(const char *format, ...) {
    va_list args;
    va_start(args, format);
    fputs("qh-window: ", stderr);
    vfprintf(stderr, format, args);
    fputc('\n', stderr);
    va_end(args);
    exit(1);
}
static void tell(const char *format, ...) {
    va_list args;
    va_start(args, format);
    vprintf(format, args);
    va_end(args);
    putchar('\n');
    fflush(stdout);
}
static bool verbose;

/* ------------------------------------------------ the two compositors --- */

static struct {   /* the hidden one */
    struct wl_display *display;
    struct wl_shm *shm;
    struct wl_seat *seat;
    struct wl_output *output;
    struct zwp_linux_dmabuf_v1 *dmabuf;
    struct ext_output_image_capture_source_manager_v1 *sources;
    struct ext_image_copy_capture_manager_v1 *copies;
    struct zwlr_virtual_pointer_manager_v1 *pointers;
    struct zwp_virtual_keyboard_manager_v1 *keyboards;
    struct zwlr_virtual_pointer_v1 *mouse;
    struct zwp_virtual_keyboard_v1 *keys;
} in;

static struct {   /* the user's */
    struct wl_display *display;
    struct wl_compositor *compositor;
    struct wl_shm *shm;
    struct wl_seat *seat;
    struct xdg_wm_base *shell;
    struct wp_viewporter *viewporter;
    struct wp_fractional_scale_manager_v1 *scales;
    struct wp_cursor_shape_manager_v1 *shapes;
    struct zxdg_decoration_manager_v1 *decorations;
    struct zwp_relative_pointer_manager_v1 *relatives;
    struct zwp_pointer_constraints_v1 *constraints;
} out;

#define BIND(field, iface, highest) \
    if (!strcmp(name, iface.name) && !field) \
        field = wl_registry_bind(reg, id, &iface, version < highest ? version : highest)

static void in_global(void *data, struct wl_registry *reg, uint32_t id,
                      const char *name, uint32_t version) {
    BIND(in.shm, wl_shm_interface, 1);
    BIND(in.seat, wl_seat_interface, 1);
    BIND(in.output, wl_output_interface, 1);
    BIND(in.dmabuf, zwp_linux_dmabuf_v1_interface, 3);
    BIND(in.sources, ext_output_image_capture_source_manager_v1_interface, 1);
    BIND(in.copies, ext_image_copy_capture_manager_v1_interface, 1);
    BIND(in.pointers, zwlr_virtual_pointer_manager_v1_interface, 1);
    BIND(in.keyboards, zwp_virtual_keyboard_manager_v1_interface, 1);
}
static void out_global(void *data, struct wl_registry *reg, uint32_t id,
                       const char *name, uint32_t version) {
    BIND(out.compositor, wl_compositor_interface, 4);
    BIND(out.shm, wl_shm_interface, 1);
    BIND(out.seat, wl_seat_interface, 5);
    BIND(out.shell, xdg_wm_base_interface, 4);
    BIND(out.viewporter, wp_viewporter_interface, 1);
    BIND(out.scales, wp_fractional_scale_manager_v1_interface, 1);
    BIND(out.shapes, wp_cursor_shape_manager_v1_interface, 1);
    BIND(out.decorations, zxdg_decoration_manager_v1_interface, 1);
    BIND(out.relatives, zwp_relative_pointer_manager_v1_interface, 1);
    BIND(out.constraints, zwp_pointer_constraints_v1_interface, 1);
}
static void global_gone(void *data, struct wl_registry *reg, uint32_t id) {}
static const struct wl_registry_listener in_registry = {in_global, global_gone};
static const struct wl_registry_listener out_registry = {out_global, global_gone};

/* How a picture lies in memory: what a compositor calls it, and what OpenGL
 * calls the same; 24 bits a pixel is what NVIDIA's reads. */
static const struct layout { uint32_t name; int bytes; GLenum gl; bool swapped; } layouts[] = {
    {WL_SHM_FORMAT_XRGB8888, 4, GL_BGRA_EXT, false}, {WL_SHM_FORMAT_ARGB8888, 4, GL_BGRA_EXT, false},
    {WL_SHM_FORMAT_XBGR8888, 4, GL_RGBA, false}, {WL_SHM_FORMAT_ABGR8888, 4, GL_RGBA, false},
    {WL_SHM_FORMAT_BGR888, 3, GL_RGB, false}, {WL_SHM_FORMAT_RGB888, 3, GL_RGB, true}};

static const struct layout *layout_of(uint32_t name) {
    for (size_t i = 0; i < sizeof layouts / sizeof *layouts; i++)
        if (layouts[i].name == name)
            return &layouts[i];
    return NULL;
}
static int stride_of(uint32_t format, int w) { return (w * layout_of(format)->bytes + 3) & ~3; }

/* A piece of memory that this program and a compositor share. */
static struct wl_buffer *shared(struct wl_shm *shm, int w, int h, uint32_t format,
                                void **data, size_t *size) {
    int stride = stride_of(format, w);
    *size = (size_t)stride * h;
    int fd = memfd_create("qh-window", MFD_CLOEXEC);
    if (fd < 0 || ftruncate(fd, *size) < 0)
        die("no memory for a picture");
    *data = mmap(NULL, *size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (*data == MAP_FAILED)
        die("no memory for a picture");
    struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, *size);
    struct wl_buffer *buffer = wl_shm_pool_create_buffer(pool, 0, w, h, stride, format);
    wl_shm_pool_destroy(pool);
    close(fd);
    return buffer;
}

/* ------------------------------------------------- the window, its size --- */

static struct {
    struct wl_surface *surface;
    struct xdg_surface *xdg;
    struct xdg_toplevel *top;
    struct wp_viewport *viewport;
    struct wl_egl_window *egl;
    struct wl_callback *callback;
    int w, h, next_w, next_h;      /* in the user's units */
    int bound_w, bound_h;
    int scale;                     /* 120ths */
    int W, H;                      /* in pixels */
    struct box picture;            /* where the hidden screen is drawn */
    struct box dirty, before[AGES];
    int kept;                      /* how many of before[] are valid */
    bool configured, maximized, fullscreen, framed, shown;
    double area_changed;
    int area_w, area_h;
} win = {.scale = 120, .framed = true};

static int px(double units) { return (int)lround(units * win.scale / 120); }

/* ------------------------------------------------------ hidden screen --- */

struct picture {
    struct wl_buffer *buffer;
    struct gbm_bo *bo;
    EGLImageKHR image;
    GLuint texture;
    void *data;
    size_t size;
    struct box stale;              /* changed since it was last filled */
};

static struct {
    struct ext_image_copy_capture_session_v1 *session;
    struct ext_image_copy_capture_frame_v1 *frame;
    int w, h, next_w, next_h;
    uint32_t shm_format, next_shm;
    dev_t device;
    uint64_t modifiers[128];
    int modifier_count;
    bool on_card, made, lost;
    struct picture pictures[PICTURES];
    int count, filling, latest;    /* latest: -1 before the first */
    struct box changed;            /* of the picture that is being filled */
    struct box fresh;              /* ready, not yet drawn */
    struct box unsettled;
    double settle_at;
} screen = {.latest = -1};

static struct {                    /* the pointer in there */
    struct ext_image_copy_capture_cursor_session_v1 *it;
    struct ext_image_copy_capture_session_v1 *session;
    struct ext_image_copy_capture_frame_v1 *frame;
    struct wl_buffer *buffer;
    void *data;
    size_t size;
    uint32_t format;
    int w, h, next_w, next_h;      /* of the image */
    int x, y, hx, hy, next_hx, next_hy;
    bool visible, has_image;
    GLuint texture;
    int tw, th;
    struct box drawn;              /* where it is in the window */
    /* the same image as the user's own pointer, while they have control */
    struct wl_surface *surface;
    struct wp_viewport *viewport;
    struct wl_buffer *copy;
    void *copy_data;
    size_t copy_size;
} arrow;

static struct gbm_device *gbm;
static EGLDisplay egl;
static EGLContext context;
static EGLSurface surface = EGL_NO_SURFACE;
static EGLConfig config;
static PFNEGLCREATEIMAGEKHRPROC create_image;
static PFNEGLDESTROYIMAGEKHRPROC destroy_image;
static PFNGLEGLIMAGETARGETTEXTURE2DOESPROC image_to_texture;
static PFNEGLQUERYDMABUFMODIFIERSEXTPROC query_modifiers;
static PFNEGLSWAPBUFFERSWITHDAMAGEKHRPROC swap_damage;
static bool has_age;

static void free_pictures(void) {
    for (int i = 0; i < PICTURES; i++) {
        struct picture *p = &screen.pictures[i];
        if (p->texture) glDeleteTextures(1, &p->texture);
        if (p->image) destroy_image(egl, p->image);
        if (p->buffer) wl_buffer_destroy(p->buffer);
        if (p->bo) gbm_bo_destroy(p->bo);
        if (p->data) munmap(p->data, p->size);
        *p = (struct picture){0};
    }
    screen.count = 0;
}

static GLuint new_texture(GLint filter) {
    GLuint id;
    glGenTextures(1, &id);
    glBindTexture(GL_TEXTURE_2D, id);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, filter);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, filter);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    return id;
}

/* The card the hidden compositor draws with. */
static struct gbm_device *open_card(dev_t device) {
    char path[300];
    snprintf(path, sizeof path, "/sys/dev/char/%u:%u/device/drm", major(device), minor(device));
    DIR *dir = opendir(path);
    struct dirent *entry;
    int fd = -1;
    while (dir && (entry = readdir(dir)))
        if (!strncmp(entry->d_name, "renderD", 7)) {
            snprintf(path, sizeof path, "/dev/dri/%s", entry->d_name);
            fd = open(path, O_RDWR | O_CLOEXEC);
            break;
        }
    if (dir) closedir(dir);
    struct gbm_device *it = fd < 0 ? NULL : gbm_create_device(fd);
    if (!it && fd >= 0) close(fd);
    return it;
}

/* Buffers on the card that both sides can use; false when there are none. */
static bool card_pictures(void) {
    if (!in.dmabuf || !screen.modifier_count || !query_modifiers || !image_to_texture)
        return false;
    EGLuint64KHR ours[256];
    EGLBoolean outside[256];
    EGLint n = 0;
    uint64_t common[128];
    int found = 0;
    if (!query_modifiers(egl, XRGB, 256, ours, outside, &n))
        return false;
    for (int i = 0; i < screen.modifier_count; i++)
        for (int k = 0; k < n; k++)
            if (screen.modifiers[i] == ours[k] && !outside[k])
                common[found++] = ours[k];
    if (!found || (!gbm && !(gbm = open_card(screen.device))))
        return false;
    for (int i = 0; i < PICTURES; i++) {
        struct picture *p = &screen.pictures[i];
        p->bo = gbm_bo_create_with_modifiers2(gbm, screen.w, screen.h, XRGB, common, found,
                                              GBM_BO_USE_RENDERING);
        if (!p->bo)
            return false;
        uint64_t modifier = gbm_bo_get_modifier(p->bo);
        struct zwp_linux_buffer_params_v1 *params = zwp_linux_dmabuf_v1_create_params(in.dmabuf);
        EGLint about[40] = {EGL_WIDTH, screen.w, EGL_HEIGHT, screen.h,
                            EGL_LINUX_DRM_FOURCC_EXT, (EGLint)XRGB};
        int at = 6;
        static const EGLint names[4][5] = {
            {EGL_DMA_BUF_PLANE0_FD_EXT, EGL_DMA_BUF_PLANE0_OFFSET_EXT, EGL_DMA_BUF_PLANE0_PITCH_EXT,
             EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT},
            {EGL_DMA_BUF_PLANE1_FD_EXT, EGL_DMA_BUF_PLANE1_OFFSET_EXT, EGL_DMA_BUF_PLANE1_PITCH_EXT,
             EGL_DMA_BUF_PLANE1_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE1_MODIFIER_HI_EXT},
            {EGL_DMA_BUF_PLANE2_FD_EXT, EGL_DMA_BUF_PLANE2_OFFSET_EXT, EGL_DMA_BUF_PLANE2_PITCH_EXT,
             EGL_DMA_BUF_PLANE2_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE2_MODIFIER_HI_EXT},
            {0}};
        int planes = gbm_bo_get_plane_count(p->bo), fds[4] = {-1, -1, -1, -1};
        if (planes > 3)
            return false;
        for (int k = 0; k < planes; k++) {
            fds[k] = gbm_bo_get_fd_for_plane(p->bo, k);
            uint32_t offset = gbm_bo_get_offset(p->bo, k), stride = gbm_bo_get_stride_for_plane(p->bo, k);
            zwp_linux_buffer_params_v1_add(params, fds[k], k, offset, stride,
                                           modifier >> 32, modifier & 0xffffffff);
            const EGLint values[5] = {fds[k], (EGLint)offset, (EGLint)stride,
                                      (EGLint)(modifier & 0xffffffff), (EGLint)(modifier >> 32)};
            for (int m = 0; m < 5; m++) {
                about[at++] = names[k][m];
                about[at++] = values[m];
            }
        }
        about[at] = EGL_NONE;
        p->image = create_image(egl, EGL_NO_CONTEXT, EGL_LINUX_DMA_BUF_EXT, NULL, about);
        if (p->image) {
            p->buffer = zwp_linux_buffer_params_v1_create_immed(params, screen.w, screen.h, XRGB, 0);
            p->texture = new_texture(GL_NEAREST);
            image_to_texture(GL_TEXTURE_2D, p->image);
        }
        zwp_linux_buffer_params_v1_destroy(params);
        for (int k = 0; k < planes; k++)
            close(fds[k]);
        if (!p->image || glGetError() != GL_NO_ERROR)
            return false;
        p->stale = (struct box){0, 0, screen.w, screen.h};
    }
    screen.count = PICTURES;
    return true;
}

static void memory_pictures(void) {
    struct picture *p = &screen.pictures[0];
    p->buffer = shared(in.shm, screen.w, screen.h, screen.shm_format, &p->data, &p->size);
    p->texture = new_texture(GL_NEAREST);
    const struct layout *it = layout_of(screen.shm_format);
    glTexImage2D(GL_TEXTURE_2D, 0, it->gl, screen.w, screen.h, 0, it->gl, GL_UNSIGNED_BYTE, NULL);
    if (it->swapped) {
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_R, GL_BLUE);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_B, GL_RED);
    }
    p->stale = (struct box){0, 0, screen.w, screen.h};
    screen.count = 1;
}

/* ... its picture as it comes in */
static void frame_transform(void *data, struct ext_image_copy_capture_frame_v1 *f, uint32_t t) {}
static void frame_damage(void *data, struct ext_image_copy_capture_frame_v1 *f,
                         int32_t x, int32_t y, int32_t w, int32_t h) {
    if (f == screen.frame)
        screen.changed = both(screen.changed, (struct box){x, y, x + w, y + h});
}
static void frame_time(void *data, struct ext_image_copy_capture_frame_v1 *f,
                       uint32_t hi, uint32_t lo, uint32_t ns) {}

static void screen_ready(void *data, struct ext_image_copy_capture_frame_v1 *f) {
    ext_image_copy_capture_frame_v1_destroy(f);
    screen.frame = NULL;
    struct picture *p = &screen.pictures[screen.filling];
    struct box all = {0, 0, screen.w, screen.h}, b = within(screen.changed, all);
    if (screen.latest < 0)
        b = all;
    for (int i = 0; i < screen.count; i++)
        screen.pictures[i].stale = both(screen.pictures[i].stale, b);
    p->stale = (struct box){0};
    if (p->data && !empty(b)) {
        glBindTexture(GL_TEXTURE_2D, p->texture);
        glPixelStorei(GL_UNPACK_ROW_LENGTH, screen.w);
        const struct layout *it = layout_of(screen.shm_format);
        glTexSubImage2D(GL_TEXTURE_2D, 0, b.x1, b.y1, b.x2 - b.x1, b.y2 - b.y1, it->gl, GL_UNSIGNED_BYTE,
                        (char *)p->data + (size_t)b.y1 * stride_of(screen.shm_format, screen.w) + b.x1 * it->bytes);
        glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
    }
    screen.latest = screen.filling;
    /* the copy may still be under way on the card, and nobody tells when it is
     * done: what changed is drawn once more with the next picture, or alone */
    screen.fresh = both(screen.fresh, both(b, screen.unsettled));
    screen.unsettled = p->data ? (struct box){0} : b;
    screen.settle_at = now() + SETTLE;
}
static void screen_failed(void *data, struct ext_image_copy_capture_frame_v1 *f, uint32_t why) {
    ext_image_copy_capture_frame_v1_destroy(f);
    screen.frame = NULL;
    if (why == EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_STOPPED)
        screen.lost = true;
    else if (why == EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_UNKNOWN && screen.on_card) {
        fprintf(stderr, "qh-window: the pictures go through memory now\n");
        screen.modifier_count = 0;
        screen.made = false;
    }
}
static const struct ext_image_copy_capture_frame_v1_listener screen_frame = {
    frame_transform, frame_damage, frame_time, screen_ready, screen_failed};

static void screen_size(void *data, struct ext_image_copy_capture_session_v1 *s, uint32_t w, uint32_t h) {
    screen.next_w = w;
    screen.next_h = h;
    screen.next_shm = 0xffffffff;
    screen.modifier_count = 0;
}
static void screen_shm(void *data, struct ext_image_copy_capture_session_v1 *s, uint32_t format) {
    if (screen.next_shm == 0xffffffff && layout_of(format))
        screen.next_shm = format;
}
static void screen_device(void *data, struct ext_image_copy_capture_session_v1 *s, struct wl_array *device) {
    if (device->size == sizeof(dev_t))
        memcpy(&screen.device, device->data, sizeof(dev_t));
}
static void screen_format(void *data, struct ext_image_copy_capture_session_v1 *s, uint32_t format,
                          struct wl_array *modifiers) {
    uint64_t *m;
    if (format == XRGB)
        wl_array_for_each(m, modifiers)
            if (screen.modifier_count < 128)
                screen.modifiers[screen.modifier_count++] = *m;
}
static void screen_done(void *data, struct ext_image_copy_capture_session_v1 *s) {
    if (screen.next_w != screen.w || screen.next_h != screen.h || screen.next_shm != screen.shm_format)
        screen.made = false;
}
static void screen_stopped(void *data, struct ext_image_copy_capture_session_v1 *s) {
    screen.lost = true;
}
static const struct ext_image_copy_capture_session_v1_listener screen_session = {
    screen_size, screen_shm, screen_device, screen_format, screen_done, screen_stopped};

static void layout(void);

static void make_pictures(void) {
    if (screen.frame)
        ext_image_copy_capture_frame_v1_destroy(screen.frame);
    screen.frame = NULL;
    free_pictures();
    screen.w = screen.next_w;
    screen.h = screen.next_h;
    screen.shm_format = screen.next_shm;
    screen.latest = -1;
    screen.fresh = screen.unsettled = (struct box){0};
    screen.on_card = !getenv("QH_WINDOW_MEMORY") && card_pictures();
    if (!screen.on_card) {
        while (glGetError() != GL_NO_ERROR) {}
        free_pictures();
        if (screen.shm_format == 0xffffffff)
            die("no way to get the pictures");
        memory_pictures();
    }
    if (verbose)
        fprintf(stderr, "qh-window: %dx%d, pictures %s\n", screen.w, screen.h,
                screen.on_card ? "stay on the card" : "through memory");
    screen.made = true;
    layout();
}

static void next_picture(void) {
    screen.filling = (screen.latest + 1) % screen.count;
    struct box b = screen.pictures[screen.filling].stale;
    screen.changed = (struct box){0};
    screen.frame = ext_image_copy_capture_session_v1_create_frame(screen.session);
    ext_image_copy_capture_frame_v1_add_listener(screen.frame, &screen_frame, NULL);
    ext_image_copy_capture_frame_v1_attach_buffer(screen.frame, screen.pictures[screen.filling].buffer);
    if (!empty(b))
        ext_image_copy_capture_frame_v1_damage_buffer(screen.frame, b.x1, b.y1, b.x2 - b.x1, b.y2 - b.y1);
    ext_image_copy_capture_frame_v1_capture(screen.frame);
}

/* ------------------------------------------- the pointer of the hidden --- */

static void user_pointer_image(void);
static void give_back(void);

static void next_arrow(void) {
    if (arrow.w != arrow.next_w || arrow.h != arrow.next_h) {
        if (arrow.buffer) {
            wl_buffer_destroy(arrow.buffer);
            munmap(arrow.data, arrow.size);
        }
        arrow.w = arrow.next_w;
        arrow.h = arrow.next_h;
        arrow.buffer = shared(in.shm, arrow.w, arrow.h, arrow.format, &arrow.data, &arrow.size);
    }
    extern const struct ext_image_copy_capture_frame_v1_listener arrow_frame;
    arrow.frame = ext_image_copy_capture_session_v1_create_frame(arrow.session);
    ext_image_copy_capture_frame_v1_add_listener(arrow.frame, &arrow_frame, NULL);
    ext_image_copy_capture_frame_v1_attach_buffer(arrow.frame, arrow.buffer);
    ext_image_copy_capture_frame_v1_damage_buffer(arrow.frame, 0, 0, arrow.w, arrow.h);
    ext_image_copy_capture_frame_v1_capture(arrow.frame);
}
static void arrow_ready(void *data, struct ext_image_copy_capture_frame_v1 *f) {
    ext_image_copy_capture_frame_v1_destroy(f);
    arrow.frame = NULL;
    if (!arrow.texture)
        arrow.texture = new_texture(GL_LINEAR);
    glBindTexture(GL_TEXTURE_2D, arrow.texture);
    GLenum format = layout_of(arrow.format)->gl;
    glTexImage2D(GL_TEXTURE_2D, 0, format, arrow.w, arrow.h, 0, format, GL_UNSIGNED_BYTE, arrow.data);
    arrow.tw = arrow.w;
    arrow.th = arrow.h;
    arrow.hx = arrow.next_hx;
    arrow.hy = arrow.next_hy;
    arrow.has_image = true;
    user_pointer_image();
}
static void arrow_failed(void *data, struct ext_image_copy_capture_frame_v1 *f, uint32_t why) {
    ext_image_copy_capture_frame_v1_destroy(f);
    arrow.frame = NULL;
    if (why == EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_STOPPED)
        arrow.session = NULL;
}
const struct ext_image_copy_capture_frame_v1_listener arrow_frame = {
    frame_transform, frame_damage, frame_time, arrow_ready, arrow_failed};

static void arrow_size(void *data, struct ext_image_copy_capture_session_v1 *s, uint32_t w, uint32_t h) {
    arrow.next_w = w;
    arrow.next_h = h;
    arrow.format = 0xffffffff;
}
static void arrow_shm(void *data, struct ext_image_copy_capture_session_v1 *s, uint32_t format) {
    if (format == WL_SHM_FORMAT_ARGB8888 || (format == WL_SHM_FORMAT_ABGR8888 && arrow.format == 0xffffffff))
        arrow.format = format;
}
static void arrow_device(void *data, struct ext_image_copy_capture_session_v1 *s, struct wl_array *device) {}
static void arrow_dmabuf(void *data, struct ext_image_copy_capture_session_v1 *s, uint32_t format,
                         struct wl_array *modifiers) {}
static void arrow_done(void *data, struct ext_image_copy_capture_session_v1 *s) {}
static void arrow_stopped(void *data, struct ext_image_copy_capture_session_v1 *s) { arrow.session = NULL; }
static const struct ext_image_copy_capture_session_v1_listener arrow_session = {
    arrow_size, arrow_shm, arrow_device, arrow_dmabuf, arrow_done, arrow_stopped};

static void pointer_followed(void);

static void arrow_enter(void *data, struct ext_image_copy_capture_cursor_session_v1 *s) {
    arrow.visible = true;
    user_pointer_image();
}
static void arrow_leave(void *data, struct ext_image_copy_capture_cursor_session_v1 *s) {
    arrow.visible = false;
    user_pointer_image();
}
static void arrow_position(void *data, struct ext_image_copy_capture_cursor_session_v1 *s, int32_t x, int32_t y) {
    arrow.x = x;
    arrow.y = y;
    pointer_followed();
}
static void arrow_hotspot(void *data, struct ext_image_copy_capture_cursor_session_v1 *s, int32_t x, int32_t y) {
    arrow.next_hx = x;
    arrow.next_hy = y;
}
static const struct ext_image_copy_capture_cursor_session_v1_listener arrow_listener = {
    arrow_enter, arrow_leave, arrow_position, arrow_hotspot};

/* ------------------------------------------------------------ the line --- */

static struct {
    char quiet[300], clear[600], hint[200], button[100];
    char old_quiet[300], old_clear[600];
    uint32_t accent;
    bool breathe, over_button, pressed, over_close;
    double done, done_from, done_at, words_at;
    struct box button_box, close_box;   /* in pixels, within the line */
    cairo_surface_t *image;
    GLuint texture;
    double next;                        /* when it has to be painted again */
    bool changed;
} line = {.accent = 0x3ddc84, .done = -1, .changed = true};

static PangoFontMap *fonts;

static void load_fonts(void) {
    char path[4096];
    ssize_t n = readlink("/proc/self/exe", path, sizeof path - 60);
    if (n > 0) {
        path[n] = 0;
        char *slash = strrchr(path, '/');
        for (int i = 0; slash && i < 2; i++) {
            strcpy(slash, i ? "/../font/Outfit-Light.ttf" : "/../font/Outfit-Regular.ttf");
            FcConfigAppFontAddFile(NULL, (const FcChar8 *)path);
        }
    }
    fonts = pango_cairo_font_map_new();
}

static PangoLayout *text(cairo_t *c, const char *words, double size, int weight, double width) {
    PangoContext *about = pango_font_map_create_context(fonts);
    cairo_font_options_t *options = cairo_font_options_create();
    cairo_font_options_set_antialias(options, CAIRO_ANTIALIAS_GRAY);
    cairo_font_options_set_hint_style(options, CAIRO_HINT_STYLE_SLIGHT);
    pango_cairo_context_set_font_options(about, options);
    cairo_font_options_destroy(options);
    PangoLayout *it = pango_layout_new(about);
    g_object_unref(about);
    PangoFontDescription *font = pango_font_description_new();
    pango_font_description_set_family(font, "Outfit, sans-serif");
    pango_font_description_set_weight(font, weight);
    pango_font_description_set_absolute_size(font, size * win.scale / 120 * PANGO_SCALE);
    pango_layout_set_font_description(it, font);
    pango_font_description_free(font);
    pango_layout_set_single_paragraph_mode(it, TRUE);
    pango_layout_set_text(it, words, -1);
    if (width >= 0) {
        pango_layout_set_ellipsize(it, PANGO_ELLIPSIZE_END);
        pango_layout_set_width(it, (int)(width * PANGO_SCALE));
    }
    pango_cairo_update_layout(c, it);
    return it;
}
static int wide(PangoLayout *it) {
    int w, h;
    pango_layout_get_pixel_size(it, &w, &h);
    return w;
}
static void color(cairo_t *c, uint32_t rgb, double alpha) {
    cairo_set_source_rgba(c, (rgb >> 16 & 255) / 255.0, (rgb >> 8 & 255) / 255.0, (rgb & 255) / 255.0, alpha);
}
/* every size of letter sits on the same height */
static void show(cairo_t *c, PangoLayout *it, double x, double middle, uint32_t rgb, double alpha) {
    int w, h;
    pango_layout_get_pixel_size(it, &w, &h);
    color(c, rgb, alpha);
    cairo_move_to(c, x, round(middle - h / 2.0));
    pango_cairo_show_layout(c, it);
    g_object_unref(it);
}
static void rounded(cairo_t *c, double x, double y, double w, double h, double r) {
    cairo_new_sub_path(c);
    cairo_arc(c, x + w - r, y + r, r, -M_PI / 2, 0);
    cairo_arc(c, x + w - r, y + h - r, r, 0, M_PI / 2);
    cairo_arc(c, x + r, y + h - r, r, M_PI / 2, M_PI);
    cairo_arc(c, x + r, y + r, r, M_PI, 3 * M_PI / 2);
    cairo_close_path(c);
}
static double ease(double t) { t = 1 - clamp(t, 0, 1); return 1 - t * t * t; }

static void line_words(cairo_t *c, const char *quiet, const char *clear, double x, double room,
                       double middle, double alpha) {
    if (alpha <= 0)
        return;
    if (*quiet) {
        PangoLayout *it = text(c, quiet, 14, PANGO_WEIGHT_LIGHT, -1);
        double w = wide(it) + px(6);
        show(c, it, x, middle, 0x8b9094, alpha);
        x += w;
        room -= w;
    }
    if (*clear && room > px(12))
        show(c, text(c, clear, 14, PANGO_WEIGHT_NORMAL, room), x, middle, 0xf6f7f7, alpha);
}

/* Paints the line as it is at this moment. */
static void paint_line(void) {
    double t = now(), s = win.scale / 120.0;
    int W = win.W, H = px(LINE);
    if (!line.image || cairo_image_surface_get_width(line.image) != W ||
        cairo_image_surface_get_height(line.image) != H) {
        if (line.image) cairo_surface_destroy(line.image);
        line.image = cairo_image_surface_create(CAIRO_FORMAT_RGB24, W, H);
    }
    cairo_t *c = cairo_create(line.image);
    color(c, 0x0d0f10, 1);
    cairo_paint(c);
    double block = fmin(W - 2 * px(12) - (win.framed ? 0 : 2 * px(30)), px(BLOCK));
    double left = round((W - block) / 2), right = left + block, middle = H / 2.0;
    double fade = clamp((t - line.words_at) / 0.2, 0, 1), out_ = clamp((t - line.words_at) / 0.11, 0, 1);
    line.next = fade < 1 ? t : 0;

    /* the right end: how to take over, or the button that gives it back */
    double end = right;
    line.button_box = (struct box){0};
    if (*line.button) {
        PangoLayout *it = text(c, line.button, 12, PANGO_WEIGHT_NORMAL, -1);
        double w = wide(it) + 2 * px(11), h = px(22);
        rounded(c, right - w + .5, middle - h / 2 + .5, w - 1, h - 1, h / 2 - 1);
        color(c, 0xffffff, line.pressed ? 0.2 : line.over_button ? 0.15 : 0.08);
        cairo_fill_preserve(c);
        color(c, 0xffffff, 0.14);
        cairo_set_line_width(c, 1);
        cairo_stroke(c);
        show(c, it, right - w + px(11), middle, 0xf6f7f7, 1);
        line.button_box = (struct box){(int)(right - w), (int)(middle - h / 2), (int)right, (int)(middle + h / 2)};
        end = right - w - px(12);
    }
    if (*line.hint && block > px(300)) {
        PangoLayout *it = text(c, line.hint, 11, PANGO_WEIGHT_NORMAL, -1);
        double w = wide(it);
        show(c, it, end - w, middle, 0x8b9094, 1);
        end -= w + px(16);
    }

    /* the arrow of the hands */
    double alpha = 1;
    if (line.breathe) {
        alpha = 0.65 + 0.35 * cos(fmod(t, 1.6) / 1.6 * 2 * M_PI);
        double step = t + 0.066;
        line.next = line.next && line.next < step ? line.next : step;
    }
    cairo_save(c);
    cairo_translate(c, left, middle - 7 * s);
    cairo_scale(c, s, s);
    cairo_move_to(c, 1.5, 0.8);
    cairo_line_to(c, 12.6, 6.1);
    cairo_line_to(c, 7.8, 7.7);
    cairo_line_to(c, 5.9, 12.4);
    cairo_close_path(c);
    color(c, line.accent, alpha);
    cairo_fill(c);
    cairo_restore(c);

    /* what they do */
    double x = left + px(24);
    if (out_ < 1)
        line_words(c, line.old_quiet, line.old_clear, x, end - x, middle - 4 * s * out_, 1 - out_);
    line_words(c, line.quiet, line.clear, x, end - x, middle + 5 * s * (1 - ease(fade)), ease(fade));

    /* how far the plan is */
    if (line.done >= 0) {
        double k = ease((t - line.done_at) / 0.32);
        double done = line.done_from + (line.done - line.done_from) * k;
        color(c, line.accent, 1);
        cairo_rectangle(c, left, H - fmax(1, 1.5 * s), block * clamp(done, 0, 1), fmax(1, 1.5 * s));
        cairo_fill(c);
        if (k < 1)
            line.next = t;
    }
    line.close_box = (struct box){0};
    if (!win.framed) {   /* nobody else gives the window a way to close it */
        double m = W - px(22), a = 4.5 * s;
        line.close_box = (struct box){W - px(38), 0, W, H};
        color(c, line.over_close ? 0xf6f7f7 : 0x8b9094, 1);
        cairo_set_line_width(c, 1.4 * s);
        cairo_set_line_cap(c, CAIRO_LINE_CAP_ROUND);
        cairo_move_to(c, m - a, middle - a);
        cairo_line_to(c, m + a, middle + a);
        cairo_move_to(c, m + a, middle - a);
        cairo_line_to(c, m - a, middle + a);
        cairo_stroke(c);
    }
    cairo_destroy(c);
    cairo_surface_flush(line.image);
    if (!line.texture)
        line.texture = new_texture(GL_NEAREST);
    glBindTexture(GL_TEXTURE_2D, line.texture);
    glPixelStorei(GL_UNPACK_ROW_LENGTH, cairo_image_surface_get_stride(line.image) / 4);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_BGRA_EXT, W, H, 0, GL_BGRA_EXT, GL_UNSIGNED_BYTE,
                 cairo_image_surface_get_data(line.image));
    glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
    line.changed = false;
}

/* ------------------------------------------------------------- drawing --- */

static GLuint resample, copy, blend, halfway_target, halfway;
static int halfway_w, halfway_h;

static GLuint program(const char *body) {
    static const char *const vertex =
        "#version 300 es\n"
        "void main() { gl_Position = vec4(gl_VertexID == 1 ? 3. : -1., gl_VertexID == 2 ? 3. : -1., 0., 1.); }";
    const char *sources[2] = {vertex, body};
    GLuint id = glCreateProgram();
    for (int i = 0; i < 2; i++) {
        GLuint shader = glCreateShader(i ? GL_FRAGMENT_SHADER : GL_VERTEX_SHADER);
        glShaderSource(shader, 1, &sources[i], NULL);
        glCompileShader(shader);
        glAttachShader(id, shader);
        glDeleteShader(shader);
    }
    glLinkProgram(id);
    GLint ok;
    glGetProgramiv(id, GL_LINK_STATUS, &ok);
    if (!ok) {
        char why[1000] = "";
        glGetProgramInfoLog(id, sizeof why, NULL, why);
        die("the graphics card refuses a program: %s", why);
    }
    return id;
}

/* One direction of a resize: every pixel of the target looks at all pixels of
 * the source that it covers (a cubic as wide as the pixel), so small letters
 * stay readable at any size; the graphics card's own filter looks at two. */
static const char *const RESAMPLE =
    "#version 300 es\n"
    "precision highp float;\n"
    "uniform highp sampler2D from; uniform float step_, top; uniform vec2 start; uniform bool down;\n"
    "out vec4 color;\n"
    "float weight(float x) { x = abs(x);\n"
    "  return x < 1. ? (1.5 * x - 2.5) * x * x + 1. : x < 2. ? ((-.5 * x + 2.5) * x - 4.) * x + 2. : 0.; }\n"
    "void main() {\n"
    "  vec2 at = vec2(gl_FragCoord.x, down ? top - gl_FragCoord.y : gl_FragCoord.y) - start;\n"
    "  float middle = (down ? at.y : at.x) * step_ - .5, r = max(step_, 1.);\n"
    "  int other = int(down ? at.x : at.y), last = (down ? textureSize(from, 0).y : textureSize(from, 0).x) - 1;\n"
    "  vec3 sum = vec3(0.); float all = 0.;\n"
    "  for (int i = int(ceil(middle - 2. * r)); i <= int(floor(middle + 2. * r)); i++) {\n"
    "    float w = weight((float(i) - middle) / r); int k = clamp(i, 0, last);\n"
    "    sum += w * texelFetch(from, down ? ivec2(other, k) : ivec2(k, other), 0).rgb; all += w; }\n"
    "  color = vec4(sum / all, 1.);\n"
    "}";
static const char *const COPY =
    "#version 300 es\n"
    "precision highp float;\n"
    "uniform highp sampler2D from; uniform vec2 start; uniform float top;\n"
    "out vec4 color;\n"
    "void main() { color = vec4(texelFetch(from, ivec2(gl_FragCoord.x - start.x, top - gl_FragCoord.y - start.y), 0).rgb, 1.); }";
static const char *const BLEND =
    "#version 300 es\n"
    "precision highp float;\n"
    "uniform sampler2D from; uniform vec4 where; uniform float top;\n"
    "out vec4 color;\n"
    "void main() { color = texture(from, (vec2(gl_FragCoord.x, top - gl_FragCoord.y) - where.xy) / where.zw); }";

static void set(GLuint id, const char *name, int n, float a, float b, float c, float d) {
    GLint at = glGetUniformLocation(id, name);
    if (n == 1) glUniform1f(at, a);
    else if (n == 2) glUniform2f(at, a, b);
    else glUniform4f(at, a, b, c, d);
}

/* draws into this box of the window only (y counts from the top) */
static bool only(struct box b, struct box limit) {
    b = within(b, limit);
    if (empty(b))
        return false;
    glScissor(b.x1, win.H - b.y2, b.x2 - b.x1, b.y2 - b.y1);
    return true;
}

static double zoom(void) { return screen.w ? (double)(win.picture.x2 - win.picture.x1) / screen.w : 1; }

/* where a part of the hidden screen is in the window, with the pixels around
 * it that the filter reaches */
static struct box in_window(struct box b) {
    double z = zoom(), reach = z == 1 ? 0 : 2 * fmax(1, z) + 1;
    struct box w = {(int)floor(win.picture.x1 + b.x1 * z - reach), (int)floor(win.picture.y1 + b.y1 * z - reach),
                    (int)ceil(win.picture.x1 + b.x2 * z + reach), (int)ceil(win.picture.y1 + b.y2 * z + reach)};
    return within(w, win.picture);
}

/* the picture at the width of the window and its own height, up to date */
static void half(struct box changed) {
    int w = win.picture.x2 - win.picture.x1;
    if (halfway_w != w || halfway_h != screen.h) {
        if (!halfway) {
            halfway = new_texture(GL_NEAREST);
            glGenFramebuffers(1, &halfway_target);
        }
        glBindTexture(GL_TEXTURE_2D, halfway);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, w, screen.h, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
        glBindFramebuffer(GL_FRAMEBUFFER, halfway_target);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, halfway, 0);
        halfway_w = w;
        halfway_h = screen.h;
        changed = (struct box){0, 0, screen.w, screen.h};
    }
    if (empty(changed))
        return;
    struct box at = in_window(changed);
    glBindFramebuffer(GL_FRAMEBUFFER, halfway_target);
    glViewport(0, 0, w, screen.h);
    glScissor(at.x1 - win.picture.x1, changed.y1, at.x2 - at.x1, changed.y2 - changed.y1);
    glUseProgram(resample);
    set(resample, "step_", 1, (float)screen.w / w, 0, 0, 0);
    set(resample, "start", 2, 0, 0, 0, 0);
    glUniform1i(glGetUniformLocation(resample, "down"), 0);
    glBindTexture(GL_TEXTURE_2D, screen.pictures[screen.latest].texture);
    glDrawArrays(GL_TRIANGLES, 0, 3);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
}

static void layout(void) {
    if (!win.configured)
        return;
    int top = win.fullscreen ? 0 : px(LINE);
    win.W = px(win.w);
    win.H = px(win.h);
    int room_w = win.W, room_h = win.H - top;
    if (room_h < 1)
        room_h = 1;
    if (room_w != win.area_w || room_h != win.area_h) {
        win.area_w = room_w;
        win.area_h = room_h;
        win.area_changed = now();
    }
    if (screen.w && screen.h) {
        double z = fmin((double)room_w / screen.w, (double)room_h / screen.h);
        if (z >= 1 && z < 1.03)
            z = 1;   /* a thin border is better than blurred letters */
        int w = z == 1 ? screen.w : (int)clamp(lround(screen.w * z), 1, room_w);
        int h = z == 1 ? screen.h : (int)clamp(lround(screen.h * z), 1, room_h);
        win.picture.x1 = (room_w - w) / 2;
        win.picture.y1 = top + (room_h - h) / 2;
        win.picture.x2 = win.picture.x1 + w;
        win.picture.y2 = win.picture.y1 + h;
    }
    halfway_w = 0;
    line.changed = true;
    win.kept = 0;
    win.dirty = (struct box){0, 0, win.W, win.H};
    if (win.egl)
        wl_egl_window_resize(win.egl, win.W, win.H, 0, 0);
    if (win.viewport)
        wp_viewport_set_destination(win.viewport, win.w, win.h);
    struct wl_region *all = wl_compositor_create_region(out.compositor);
    wl_region_add(all, 0, 0, win.w, win.h);
    wl_surface_set_opaque_region(win.surface, all);
    wl_region_destroy(all);
}

static void frame_done(void *data, struct wl_callback *callback, uint32_t time) {
    wl_callback_destroy(callback);
    win.callback = NULL;
}
static const struct wl_callback_listener frame_listener = {frame_done};

static bool user_has_it;

static struct box arrow_place(void) {
    if (!arrow.visible || !arrow.has_image || user_has_it || screen.latest < 0)
        return (struct box){0};
    double z = zoom(), size = fmax(z, fmin(1, 0.6 * win.scale / 120));
    double x = win.picture.x1 + (arrow.x + .5) * z - arrow.hx * size;
    double y = win.picture.y1 + (arrow.y + .5) * z - arrow.hy * size;
    return (struct box){(int)lround(x), (int)lround(y), (int)lround(x + arrow.tw * size),
                        (int)lround(y + arrow.th * size)};
}

static void draw(void) {
    static bool first = true;
    struct box all = {0, 0, win.W, win.H}, head = {0, 0, win.W, win.fullscreen ? 0 : px(LINE)};
    if (surface == EGL_NO_SURFACE) {
        win.egl = wl_egl_window_create(win.surface, win.W, win.H);
        surface = eglCreateWindowSurface(egl, config, (EGLNativeWindowType)win.egl, NULL);
        if (surface == EGL_NO_SURFACE || !eglMakeCurrent(egl, surface, surface, context))
            die("no window to draw in (0x%x)", eglGetError());
        eglSwapInterval(egl, 0);
        glEnable(GL_SCISSOR_TEST);
    }
    if (empty(head)) {
        line.changed = false;
        line.next = 0;
    } else if (line.changed || (line.next && now() >= line.next)) {
        paint_line();
        win.dirty = both(win.dirty, head);
    }
    struct box place = arrow_place();
    if (memcmp(&place, &arrow.drawn, sizeof place)) {
        win.dirty = both(win.dirty, within(both(place, arrow.drawn), win.picture));
        arrow.drawn = place;
    }
    bool scaled = screen.latest >= 0 && zoom() != 1;
    if (screen.latest >= 0) {
        if (scaled)
            half(screen.fresh);
        if (!empty(screen.fresh))
            win.dirty = both(win.dirty, in_window(screen.fresh));
        screen.fresh = (struct box){0};
    }
    win.dirty = within(win.dirty, all);
    if (empty(win.dirty))
        return;

    /* the buffer to draw in is some pictures old: repair what changed since */
    EGLint age = 0;
    if (has_age)
        eglQuerySurface(egl, surface, EGL_BUFFER_AGE_EXT, &age);
    struct box paint = win.dirty;
    if (age < 1 || age - 1 > win.kept)
        paint = all;
    else
        for (int i = 0; i < age - 1; i++)
            paint = both(paint, win.before[i]);
    glViewport(0, 0, win.W, win.H);
    only(paint, all);
    glClearColor(0x0d / 255.f, 0x0f / 255.f, 0x10 / 255.f, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    if (screen.latest >= 0 && only(paint, win.picture)) {
        if (scaled) {
            glUseProgram(resample);
            set(resample, "step_", 1, (float)screen.h / (win.picture.y2 - win.picture.y1), 0, 0, 0);
            set(resample, "start", 2, win.picture.x1, win.picture.y1, 0, 0);
            set(resample, "top", 1, win.H, 0, 0, 0);
            glUniform1i(glGetUniformLocation(resample, "down"), 1);
            glBindTexture(GL_TEXTURE_2D, halfway);
        } else {
            glUseProgram(copy);
            set(copy, "start", 2, win.picture.x1, win.picture.y1, 0, 0);
            set(copy, "top", 1, win.H, 0, 0, 0);
            glBindTexture(GL_TEXTURE_2D, screen.pictures[screen.latest].texture);
        }
        glDrawArrays(GL_TRIANGLES, 0, 3);
        if (!empty(place) && only(within(paint, win.picture), place)) {
            glEnable(GL_BLEND);
            glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
            glUseProgram(blend);
            set(blend, "where", 4, place.x1, place.y1, place.x2 - place.x1, place.y2 - place.y1);
            set(blend, "top", 1, win.H, 0, 0, 0);
            glBindTexture(GL_TEXTURE_2D, arrow.texture);
            glDrawArrays(GL_TRIANGLES, 0, 3);
            glDisable(GL_BLEND);
        }
    }
    if (line.texture && only(paint, head)) {
        glUseProgram(copy);
        set(copy, "start", 2, 0, 0, 0, 0);
        set(copy, "top", 1, win.H, 0, 0, 0);
        glBindTexture(GL_TEXTURE_2D, line.texture);
        glDrawArrays(GL_TRIANGLES, 0, 3);
    }
    win.callback = wl_surface_frame(win.surface);
    wl_callback_add_listener(win.callback, &frame_listener, NULL);
    EGLint rect[4] = {win.dirty.x1, win.H - win.dirty.y2, win.dirty.x2 - win.dirty.x1, win.dirty.y2 - win.dirty.y1};
    if (!(swap_damage ? swap_damage(egl, surface, rect, 1) : eglSwapBuffers(egl, surface)))
        die("drawing failed (0x%x)", eglGetError());
    memmove(win.before + 1, win.before, sizeof win.before - sizeof win.before[0]);
    win.before[0] = win.dirty;
    if (win.kept < AGES)
        win.kept++;
    win.dirty = (struct box){0};
    if (first && screen.latest >= 0) {
        first = false;
        tell("shown\t%d\t%d", screen.w, screen.h);
    }
}

static void start_drawing(void) {
    egl = eglGetPlatformDisplay(EGL_PLATFORM_WAYLAND_KHR, out.display, NULL);
    if (egl == EGL_NO_DISPLAY || !eglInitialize(egl, NULL, NULL))
        die("no way to draw on this desktop (EGL)");
    eglBindAPI(EGL_OPENGL_ES_API);
    static const EGLint want[] = {EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8,
                                  EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 0, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
                                  EGL_NONE};
    EGLConfig some[64];
    EGLint n = 0;
    if (!eglChooseConfig(egl, want, some, 64, &n) || !n)
        die("no way to draw on this desktop (OpenGL ES 3)");
    config = some[0];
    for (int i = 0; i < n; i++) {   /* the first with exactly 8 bits and no alpha */
        EGLint red, alpha;
        eglGetConfigAttrib(egl, some[i], EGL_RED_SIZE, &red);
        eglGetConfigAttrib(egl, some[i], EGL_ALPHA_SIZE, &alpha);
        if (red == 8 && alpha == 0) {
            config = some[i];
            break;
        }
    }
    static const EGLint version[] = {EGL_CONTEXT_MAJOR_VERSION, 3, EGL_NONE};
    context = eglCreateContext(egl, config, EGL_NO_CONTEXT, version);
    if (!context || !eglMakeCurrent(egl, EGL_NO_SURFACE, EGL_NO_SURFACE, context))
        die("no way to draw on this desktop (0x%x)", eglGetError());
    const char *has = eglQueryString(egl, EGL_EXTENSIONS);
    has_age = strstr(has, "EGL_EXT_buffer_age") != NULL;
    if (strstr(has, "EGL_EXT_swap_buffers_with_damage"))
        swap_damage = (void *)eglGetProcAddress("eglSwapBuffersWithDamageEXT");
    else if (strstr(has, "EGL_KHR_swap_buffers_with_damage"))
        swap_damage = (void *)eglGetProcAddress("eglSwapBuffersWithDamageKHR");
    if (strstr(has, "EGL_EXT_image_dma_buf_import_modifiers")) {
        query_modifiers = (void *)eglGetProcAddress("eglQueryDmaBufModifiersEXT");
        create_image = (void *)eglGetProcAddress("eglCreateImageKHR");
        destroy_image = (void *)eglGetProcAddress("eglDestroyImageKHR");
        image_to_texture = (void *)eglGetProcAddress("glEGLImageTargetTexture2DOES");
    }
    if (verbose)
        fprintf(stderr, "qh-window: %s, age %d, damage %d\n", glGetString(GL_RENDERER), has_age, swap_damage != NULL);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 4);
    resample = program(RESAMPLE);
    copy = program(COPY);
    blend = program(BLEND);
}

/* ------------------------------------------- the user's mouse and keys --- */

static struct {
    struct wl_pointer *mouse;
    struct wl_keyboard *keys;
    struct wp_cursor_shape_device_v1 *shapes;
    struct zwp_locked_pointer_v1 *lock;
    struct zwp_relative_pointer_v1 *relative;
    struct xkb_context *xkb;
    struct xkb_keymap *map;
    struct xkb_state *state;
    int map_fd;
    uint32_t map_size, mods[4];
    uint32_t serial;               /* of the pointer's arrival */
    double x, y;                   /* where it is, in pixels of the window */
    bool over, focus;
    uint32_t held_keys[32], held_buttons[16];
    int key_count, button_count;
    double esc_at, click_at;
    uint32_t lone;                 /* the key back, down with no other */
    double lone_at;
    /* the pointer in there */
    bool resync;
    double at_x, at_y;             /* where it should be */
    double moved_from, moved;      /* ... since when it has not followed */
    /* one frame of the wheel */
    wl_fixed_t wheel[2];
    int steps[2];
    bool stop[2], turned;
    int source;
} user = {.map_fd = -1, .source = -1};

static xkb_keysym_t back[8];
static int back_count;

static void back_keys(const char *names) {
    char name[64];
    for (int n; sscanf(names, "%63s%n", name, &n) == 1; names += n) {
        xkb_keysym_t sym = xkb_keysym_from_name(name, XKB_KEYSYM_CASE_INSENSITIVE);
        if (sym != XKB_KEY_NoSymbol && back_count < 8)
            back[back_count++] = sym;
    }
}

static bool on_picture(void) {
    return user.x >= win.picture.x1 && user.x < win.picture.x2 && user.y >= win.picture.y1 && user.y < win.picture.y2;
}
static bool inside(struct box b) { return user.x >= b.x1 && user.x < b.x2 && user.y >= b.y1 && user.y < b.y2; }

/* The user's own pointer over the window: the one of the program under it
 * once they have control, else the usual arrow. */
static void user_pointer_image(void) {
    if (!user.mouse || !user.over)
        return;
    bool theirs = user_has_it && (on_picture() || user.button_count);
    if (theirs && arrow.it && (!arrow.visible || user.lock)) {
        wl_pointer_set_cursor(user.mouse, user.serial, NULL, 0, 0);
        return;
    }
    if ((!theirs || !arrow.it || !arrow.has_image) && user.shapes) {
        wp_cursor_shape_device_v1_set_shape(user.shapes, user.serial, WP_CURSOR_SHAPE_DEVICE_V1_SHAPE_DEFAULT);
        return;
    }
    if (!arrow.has_image)
        return;
    if (!arrow.surface)
        arrow.surface = wl_compositor_create_surface(out.compositor);
    if (arrow.copy) {
        wl_buffer_destroy(arrow.copy);
        munmap(arrow.copy_data, arrow.copy_size);
    }
    arrow.copy = shared(out.shm, arrow.tw, arrow.th, WL_SHM_FORMAT_ARGB8888, &arrow.copy_data, &arrow.copy_size);
    const uint32_t *from = arrow.data;
    uint32_t *to = arrow.copy_data;
    for (int i = 0; i < arrow.tw * arrow.th; i++)
        to[i] = arrow.format == WL_SHM_FORMAT_ARGB8888 ? from[i] : (from[i] & 0xff00ff00) | (from[i] & 255) << 16 | (from[i] >> 16 & 255);
    wl_surface_attach(arrow.surface, arrow.copy, 0, 0);
    wl_surface_damage_buffer(arrow.surface, 0, 0, arrow.tw, arrow.th);
    wl_surface_commit(arrow.surface);
    wl_pointer_set_cursor(user.mouse, user.serial, arrow.surface, arrow.hx, arrow.hy);
}

static void lock_pointer(bool on);

/* Movements go in as steps, so a program that holds the pointer and turns a
 * view with it gets them as from a mouse; only the first is a place. */
static void move_in_there(double x, double y) {
    if (!in.mouse || !screen.w)
        return;
    x = clamp(x, 0, screen.w - 1 / 256.0);
    y = clamp(y, 0, screen.h - 1 / 256.0);
    double t = now();
    if (user.resync) {
        user.resync = false;
        zwlr_virtual_pointer_v1_motion_absolute(in.mouse, now_ms(), (uint32_t)(x * 256), (uint32_t)(y * 256),
                                                screen.w * 256, screen.h * 256);
        user.at_x = floor(x * 256) / 256;
        user.at_y = floor(y * 256) / 256;
        user.moved = 0;
    } else {
        wl_fixed_t dx = wl_fixed_from_double(x - user.at_x), dy = wl_fixed_from_double(y - user.at_y);
        if (!dx && !dy)
            return;
        zwlr_virtual_pointer_v1_motion(in.mouse, now_ms(), dx, dy);
        user.at_x += wl_fixed_to_double(dx);
        user.at_y += wl_fixed_to_double(dy);
        if (!user.moved)
            user.moved_from = t;
        user.moved += hypot(wl_fixed_to_double(dx), wl_fixed_to_double(dy));
    }
    zwlr_virtual_pointer_v1_frame(in.mouse);
    if (arrow.it && arrow.visible && user.moved > 20 && t - user.moved_from > 0.2)
        lock_pointer(true);   /* it stays where it is: a program holds it */
}

/* The hidden compositor says where the pointer is now. */
static void pointer_followed(void) {
    if (!user_has_it)
        return;
    user.moved = 0;
    if (user.lock && !win.fullscreen)
        lock_pointer(false);
    else if (now() - user.moved_from > 0.1 && hypot(arrow.x - user.at_x, arrow.y - user.at_y) > 2)
        user.resync = true;   /* a program has put it somewhere else */
}

static void relative_motion(void *data, struct zwp_relative_pointer_v1 *r, uint32_t hi, uint32_t lo,
                            wl_fixed_t dx, wl_fixed_t dy, wl_fixed_t rx, wl_fixed_t ry) {
    if (!user.lock || !in.mouse)
        return;
    zwlr_virtual_pointer_v1_motion(in.mouse, now_ms(), dx, dy);
    zwlr_virtual_pointer_v1_frame(in.mouse);
}
static const struct zwp_relative_pointer_v1_listener relative_listener = {relative_motion};
static void lock_on(void *data, struct zwp_locked_pointer_v1 *l) {}
static void lock_off(void *data, struct zwp_locked_pointer_v1 *l) {}
static const struct zwp_locked_pointer_v1_listener lock_listener = {lock_on, lock_off};

static void lock_pointer(bool on) {
    if (on == (user.lock != NULL) || (on && (!out.relatives || !out.constraints || !user.over)))
        return;
    if (on) {
        user.relative = zwp_relative_pointer_manager_v1_get_relative_pointer(out.relatives, user.mouse);
        zwp_relative_pointer_v1_add_listener(user.relative, &relative_listener, NULL);
        user.lock = zwp_pointer_constraints_v1_lock_pointer(out.constraints, win.surface, user.mouse, NULL,
                                                            ZWP_POINTER_CONSTRAINTS_V1_LIFETIME_PERSISTENT);
        zwp_locked_pointer_v1_add_listener(user.lock, &lock_listener, NULL);
    } else {
        zwp_locked_pointer_v1_destroy(user.lock);
        zwp_relative_pointer_v1_destroy(user.relative);
        user.lock = NULL;
        user.relative = NULL;
        user.resync = true;
    }
    user_pointer_image();
}

/* In full screen there is nowhere else to go with the mouse: a program that
 * hides the pointer gets all of its movements. */
static void consider_lock(void) {
    if (win.fullscreen && user_has_it && user.focus && arrow.it)
        lock_pointer(!arrow.visible);
    else if (user.lock && (!user_has_it || !user.focus))
        lock_pointer(false);
}

static void follow_mouse(void) {
    if (user_has_it && !user.lock && (on_picture() || user.button_count))
        move_in_there((user.x - win.picture.x1) / zoom(), (user.y - win.picture.y1) / zoom());
}

static void p_motion(void *data, struct wl_pointer *p, uint32_t time, wl_fixed_t x, wl_fixed_t y) {
    bool was = on_picture(), button = line.over_button, close = line.over_close;
    user.x = wl_fixed_to_double(x) * win.scale / 120;
    user.y = wl_fixed_to_double(y) * win.scale / 120;
    line.over_button = !win.fullscreen && inside(line.button_box);
    line.over_close = !win.fullscreen && inside(line.close_box);
    if (button != line.over_button || close != line.over_close)
        line.changed = true;
    if (was != on_picture())
        user_pointer_image();
    follow_mouse();
}
static void p_enter(void *data, struct wl_pointer *p, uint32_t serial, struct wl_surface *s,
                    wl_fixed_t x, wl_fixed_t y) {
    if (s != win.surface)
        return;
    user.serial = serial;
    user.over = user.resync = true;
    p_motion(data, p, 0, x, y);
    user_pointer_image();
}
static void release_buttons(void) {
    while (user.button_count) {
        zwlr_virtual_pointer_v1_button(in.mouse, now_ms(), user.held_buttons[--user.button_count],
                                       WL_POINTER_BUTTON_STATE_RELEASED);
        zwlr_virtual_pointer_v1_frame(in.mouse);
    }
}
static void p_leave(void *data, struct wl_pointer *p, uint32_t serial, struct wl_surface *s) {
    user.over = false;
    release_buttons();
    if (line.over_button || line.over_close || line.pressed)
        line.changed = true;
    line.over_button = line.over_close = line.pressed = false;
}
static void p_button(void *data, struct wl_pointer *p, uint32_t serial, uint32_t time, uint32_t button,
                     uint32_t state) {
    bool down = state == WL_POINTER_BUTTON_STATE_PRESSED;
    if (!down)
        for (int i = 0; i < user.button_count; i++)
            if (user.held_buttons[i] == button) {
                user.held_buttons[i] = user.held_buttons[--user.button_count];
                zwlr_virtual_pointer_v1_button(in.mouse, now_ms(), button, state);
                zwlr_virtual_pointer_v1_frame(in.mouse);
                if (!user.button_count)
                    user_pointer_image();
                return;
            }
    if (down && user_has_it && (on_picture() || user.lock)) {
        user.lone = 0;
        follow_mouse();
        if (user.button_count < 16) {
            user.held_buttons[user.button_count++] = button;
            zwlr_virtual_pointer_v1_button(in.mouse, now_ms(), button, state);
            zwlr_virtual_pointer_v1_frame(in.mouse);
        }
        return;
    }
    if (win.fullscreen || user.y >= px(LINE))
        return;
    if (button == BTN_LEFT) {
        if (line.over_button || line.pressed) {
            if (!down && line.pressed && line.over_button)
                give_back();
            line.pressed = down && line.over_button;
            line.changed = true;
        } else if (line.over_close) {
            if (down)
                tell("close");
        } else if (down) {   /* the line is also what a title bar is */
            double t = now();
            if (t - user.click_at < 0.4) {
                if (win.maximized) xdg_toplevel_unset_maximized(win.top);
                else xdg_toplevel_set_maximized(win.top);
                user.click_at = 0;
            } else {
                user.click_at = t;
                xdg_toplevel_move(win.top, out.seat, serial);
            }
        }
    } else if (button == BTN_RIGHT && down)
        xdg_toplevel_show_window_menu(win.top, out.seat, serial, (int)(user.x * 120 / win.scale),
                                      (int)(user.y * 120 / win.scale));
}
static void p_axis(void *data, struct wl_pointer *p, uint32_t time, uint32_t axis, wl_fixed_t value) {
    if (axis < 2) {
        user.wheel[axis] += value;
        user.turned = true;
    }
}
static void p_source(void *data, struct wl_pointer *p, uint32_t source) { user.source = source; }
static void p_stop(void *data, struct wl_pointer *p, uint32_t time, uint32_t axis) {
    if (axis < 2)
        user.stop[axis] = user.turned = true;
}
static void p_steps(void *data, struct wl_pointer *p, uint32_t axis, int32_t steps) {
    if (axis < 2)
        user.steps[axis] += steps;
}
static void p_frame(void *data, struct wl_pointer *p) {
    if (user.turned && user_has_it && (on_picture() || user.lock)) {
        uint32_t t = now_ms();
        follow_mouse();
        if (user.source >= 0)
            zwlr_virtual_pointer_v1_axis_source(in.mouse, user.source);
        for (int i = 0; i < 2; i++) {
            if (user.steps[i])
                zwlr_virtual_pointer_v1_axis_discrete(in.mouse, t, i, user.wheel[i], user.steps[i]);
            else if (user.wheel[i])
                zwlr_virtual_pointer_v1_axis(in.mouse, t, i, user.wheel[i]);
            if (user.stop[i])
                zwlr_virtual_pointer_v1_axis_stop(in.mouse, t, i);
        }
        zwlr_virtual_pointer_v1_frame(in.mouse);
    }
    memset(user.wheel, 0, sizeof user.wheel);
    memset(user.steps, 0, sizeof user.steps);
    user.stop[0] = user.stop[1] = user.turned = false;
    user.source = -1;
}
static const struct wl_pointer_listener pointer_listener = {
    p_enter, p_leave, p_motion, p_button, p_axis, p_frame, p_source, p_stop, p_steps};

static void give_keymap(void) {
    if (in.keys && user.map_fd >= 0)
        zwp_virtual_keyboard_v1_keymap(in.keys, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, user.map_fd, user.map_size);
}
static void k_keymap(void *data, struct wl_keyboard *k, uint32_t format, int32_t fd, uint32_t size) {
    char *text = format == WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1 ? mmap(NULL, size, PROT_READ, MAP_PRIVATE, fd, 0) : MAP_FAILED;
    if (text == MAP_FAILED) {
        close(fd);
        return;
    }
    if (user.map_fd >= 0) close(user.map_fd);
    user.map_fd = fd;
    user.map_size = size;
    xkb_state_unref(user.state);
    xkb_keymap_unref(user.map);
    user.map = xkb_keymap_new_from_buffer(user.xkb, text, strnlen(text, size), XKB_KEYMAP_FORMAT_TEXT_V1, 0);
    user.state = user.map ? xkb_state_new(user.map) : NULL;
    munmap(text, size);
    give_keymap();
}
static void give_modifiers(bool held) {
    if (in.keys && user.map_fd >= 0)
        zwp_virtual_keyboard_v1_modifiers(in.keys, held ? user.mods[0] : 0, held ? user.mods[1] : 0,
                                          user.mods[2], user.mods[3]);
}
static void release_keys(void) {
    while (user.key_count)
        zwp_virtual_keyboard_v1_key(in.keys, now_ms(), user.held_keys[--user.key_count], 0);
    give_modifiers(false);
    user.lone = 0;
}
static void k_enter(void *data, struct wl_keyboard *k, uint32_t serial, struct wl_surface *s, struct wl_array *keys) {
    user.focus = true;
    user.esc_at = 0;
    tell("in");
    consider_lock();
}
static void k_leave(void *data, struct wl_keyboard *k, uint32_t serial, struct wl_surface *s) {
    user.focus = false;
    if (user_has_it)
        release_keys();
    tell("out");
    consider_lock();
}
static void k_key(void *data, struct wl_keyboard *k, uint32_t serial, uint32_t time, uint32_t key, uint32_t down) {
    double t = now();
    xkb_keysym_t sym = user.state ? xkb_state_key_get_one_sym(user.state, key + 8) : XKB_KEY_NoSymbol;
    if (down > 1)
        return;
    if (!user_has_it) {
        if (down && sym == XKB_KEY_Escape && t - user.esc_at <= ESC_TWICE) {
            user.esc_at = 0;
            tell("take");
        } else if (down)
            user.esc_at = sym == XKB_KEY_Escape ? t : 0;
        return;
    }
    bool give = false;
    if (down) {
        user.lone = 0;
        for (int i = 0; i < back_count; i++)
            if (sym == back[i]) {
                if (sym < XKB_KEY_Shift_L || sym > XKB_KEY_Hyper_R) {
                    give_back();
                    return;
                }
                user.lone = key;   /* a modifier gives it back when tapped alone */
                user.lone_at = t;
            }
        if (user.key_count == 32)
            return;
        user.held_keys[user.key_count++] = key;
    } else {
        int i = 0;
        while (i < user.key_count && user.held_keys[i] != key)
            i++;
        if (i == user.key_count)
            return;   /* it went down before they took over */
        user.held_keys[i] = user.held_keys[--user.key_count];
        give = user.lone == key && t - user.lone_at < 0.5;
        user.lone = 0;
    }
    zwp_virtual_keyboard_v1_key(in.keys, now_ms(), key, down);
    if (give)
        give_back();
}
static void k_modifiers(void *data, struct wl_keyboard *k, uint32_t serial, uint32_t depressed, uint32_t latched,
                        uint32_t locked, uint32_t group) {
    user.mods[0] = depressed, user.mods[1] = latched, user.mods[2] = locked, user.mods[3] = group;
    if (user.state)
        xkb_state_update_mask(user.state, depressed, latched, locked, 0, 0, group);
    if (user_has_it)
        give_modifiers(true);
}
static void k_repeat(void *data, struct wl_keyboard *k, int32_t rate, int32_t delay) {}
static const struct wl_keyboard_listener keyboard_listener = {
    k_keymap, k_enter, k_leave, k_key, k_modifiers, k_repeat};

/* The last mouse or keyboard may be unplugged: nothing comes from it any more, also once there is another one. */
static void s_capabilities(void *data, struct wl_seat *seat, uint32_t can) {
    bool mouse = can & WL_SEAT_CAPABILITY_POINTER, keys = can & WL_SEAT_CAPABILITY_KEYBOARD;
    if (mouse && !user.mouse) {
        user.mouse = wl_seat_get_pointer(seat);
        wl_pointer_add_listener(user.mouse, &pointer_listener, NULL);
        if (out.shapes)
            user.shapes = wp_cursor_shape_manager_v1_get_pointer(out.shapes, user.mouse);
    } else if (!mouse && user.mouse) {
        lock_pointer(false);
        p_leave(data, user.mouse, 0, win.surface);
        if (user.shapes)
            wp_cursor_shape_device_v1_destroy(user.shapes);
        wl_pointer_release(user.mouse);
        user.shapes = NULL;
        user.mouse = NULL;
    }
    if (keys && !user.keys) {
        user.keys = wl_seat_get_keyboard(seat);
        wl_keyboard_add_listener(user.keys, &keyboard_listener, NULL);
    } else if (!keys && user.keys) {
        if (user.focus)
            k_leave(data, user.keys, 0, win.surface);
        wl_keyboard_release(user.keys);
        user.keys = NULL;
    }
}
static void s_name(void *data, struct wl_seat *seat, const char *name) {}
static const struct wl_seat_listener seat_listener = {s_capabilities, s_name};

static void hands(bool theirs) {
    if (theirs == user_has_it || (theirs && (!in.pointers || !in.keyboards)))
        return;
    if (theirs) {
        if (!in.keys) {
            in.keys = zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(in.keyboards, in.seat);
            give_keymap();
        }
        user_has_it = user.resync = true;
        user.lone = 0;
        give_modifiers(true);
        if (user.over)
            follow_mouse();
    } else {
        release_buttons();
        release_keys();
        user_has_it = false;
        user.esc_at = 0;
    }
    consider_lock();
    user_pointer_image();
}

/* From the user's hands to the AI's: all of theirs has arrived in there before anybody hears of it, and nothing
   that they do afterwards does. */
static void give_back(void) {
    hands(false);
    wl_display_flush(in.display);
    tell("give");
}

/* ------------------------------------------------- the window's events --- */

static void shell_ping(void *data, struct xdg_wm_base *base, uint32_t serial) { xdg_wm_base_pong(base, serial); }
static const struct xdg_wm_base_listener shell_listener = {shell_ping};

static void surface_configure(void *data, struct xdg_surface *s, uint32_t serial) {
    xdg_surface_ack_configure(s, serial);
    int w = win.next_w, h = win.next_h;
    if (w <= 0 || h <= 0) {   /* ours to choose: all of it, if there is room */
        double most_w = win.bound_w ? win.bound_w * 0.9 : 1280, most_h = win.bound_h ? win.bound_h * 0.9 : 900;
        double k = fmin(1, fmin(most_w * win.scale / 120 / screen.next_w,
                                (most_h - LINE) * win.scale / 120 / screen.next_h));
        if (win.w && w <= 0) w = win.w;
        if (win.h && h <= 0) h = win.h;
        if (w <= 0) w = (int)lround(screen.next_w * k * 120 / win.scale);
        if (h <= 0) h = (int)lround(screen.next_h * k * 120 / win.scale) + LINE;
    }
    if (!win.configured || w != win.w || h != win.h) {
        win.w = w;
        win.h = h;
        win.configured = true;
        layout();
    }
    consider_lock();
}
static const struct xdg_surface_listener surface_listener = {surface_configure};

static void top_configure(void *data, struct xdg_toplevel *t, int32_t w, int32_t h, struct wl_array *states) {
    bool full = false, maximized = false;
    uint32_t *state;
    wl_array_for_each(state, states) {
        full |= *state == XDG_TOPLEVEL_STATE_FULLSCREEN;
        maximized |= *state == XDG_TOPLEVEL_STATE_MAXIMIZED;
    }
    win.next_w = w;
    win.next_h = h;
    win.maximized = maximized;
    if (full != win.fullscreen) {
        win.fullscreen = full;
        layout();
    }
}
static void top_close(void *data, struct xdg_toplevel *t) { tell("close"); }
static void top_bounds(void *data, struct xdg_toplevel *t, int32_t w, int32_t h) {
    win.bound_w = w;
    win.bound_h = h;
}
static const struct xdg_toplevel_listener top_listener = {.configure = top_configure, .close = top_close,
                                                          .configure_bounds = top_bounds};

static void scale_preferred(void *data, struct wp_fractional_scale_v1 *f, uint32_t scale) {
    if ((int)scale != win.scale) {
        win.scale = scale;
        layout();
    }
}
static const struct wp_fractional_scale_v1_listener scale_listener = {scale_preferred};

static void frame_mode(void *data, struct zxdg_toplevel_decoration_v1 *d, uint32_t mode) {
    win.framed = mode == ZXDG_TOPLEVEL_DECORATION_V1_MODE_SERVER_SIDE;
    line.changed = true;
}
static const struct zxdg_toplevel_decoration_v1_listener frame_mode_listener = {frame_mode};

static void open_window(const char *title) {
    win.surface = wl_compositor_create_surface(out.compositor);
    win.xdg = xdg_wm_base_get_xdg_surface(out.shell, win.surface);
    xdg_surface_add_listener(win.xdg, &surface_listener, NULL);
    win.top = xdg_surface_get_toplevel(win.xdg);
    xdg_toplevel_add_listener(win.top, &top_listener, NULL);
    xdg_toplevel_set_app_id(win.top, "qwen-hands");
    xdg_toplevel_set_title(win.top, title);
    xdg_toplevel_set_min_size(win.top, 200, 120);
    if (out.viewporter) {
        win.viewport = wp_viewporter_get_viewport(out.viewporter, win.surface);
        if (out.scales)
            wp_fractional_scale_v1_add_listener(
                wp_fractional_scale_manager_v1_get_fractional_scale(out.scales, win.surface), &scale_listener, NULL);
    }
    if (out.decorations) {
        struct zxdg_toplevel_decoration_v1 *d =
            zxdg_decoration_manager_v1_get_toplevel_decoration(out.decorations, win.top);
        zxdg_toplevel_decoration_v1_add_listener(d, &frame_mode_listener, NULL);
        zxdg_toplevel_decoration_v1_set_mode(d, ZXDG_TOPLEVEL_DECORATION_V1_MODE_SERVER_SIDE);
    } else
        win.framed = false;
    wl_surface_commit(win.surface);
}

/* ------------------------------------------------------- what it is told --- */

static void field(char *to, size_t size, char **from) {
    char *part = strsep(from, "\t");
    snprintf(to, size, "%s", part ? part : "");
}

static bool obey(char *words) {
    char *what = strsep(&words, "\t");
    if (!strcmp(what, "quit"))
        return false;
    if (!strcmp(what, "title") && words)
        xdg_toplevel_set_title(win.top, words);
    else if (!strcmp(what, "hands") && words)
        hands(*words == '1');
    else if (!strcmp(what, "line") && words) {
        char accent[16], done[32], quiet[sizeof line.quiet], clear[sizeof line.clear];
        field(accent, sizeof accent, &words);
        field(done, sizeof done, &words);
        field(quiet, sizeof quiet, &words);
        field(clear, sizeof clear, &words);
        field(line.hint, sizeof line.hint, &words);
        field(line.button, sizeof line.button, &words);
        line.accent = strtoul(accent, NULL, 16);
        line.breathe = strchr(accent, '*') != NULL;
        if (strcmp(quiet, line.quiet) || strcmp(clear, line.clear)) {
            strcpy(line.old_quiet, line.quiet);
            strcpy(line.old_clear, line.clear);
            strcpy(line.quiet, quiet);
            strcpy(line.clear, clear);
            line.words_at = now();
        }
        double to = strtod(done, NULL);
        if (to != line.done) {
            line.done_from = line.done < 0 || to < line.done ? 0 : line.done;
            line.done = to;
            line.done_at = now();
        }
        line.changed = true;
    }
    return true;
}

/* false once there is nobody left to listen to */
static bool listen_(void) {
    static char buffer[8192];
    static size_t used;
    ssize_t n = read(0, buffer + used, sizeof buffer - 1 - used);
    if (n < 0)
        return errno == EAGAIN || errno == EINTR;
    if (n == 0)
        return false;
    used += n;
    char *start = buffer, *end;
    while ((end = memchr(start, '\n', used - (start - buffer)))) {
        *end = 0;
        if (!obey(start))
            return false;
        start = end + 1;
    }
    used -= start - buffer;
    memmove(buffer, start, used);
    if (used == sizeof buffer - 1)
        used = 0;   /* nobody sends lines that long */
    return true;
}

static void need(const void *it, const char *what, const char *whose) {
    if (!it)
        die("%s desktop has no %s", whose, what);
}

static double born;

/* once the last picture has been shown, and not before there is a first */
static bool may_draw(double t) {
    return win.configured && !win.callback && (screen.latest >= 0 || t - born > 0.5);
}

/* When there is something to do again if nothing comes in. */
static double next_turn(void) {
    double t = now(), next = t + 3600;
    if (may_draw(t)) {
        struct box place = arrow_place();
        if (line.changed || !empty(win.dirty) || !empty(screen.fresh) || memcmp(&place, &arrow.drawn, sizeof place))
            return t;
        if (line.next)
            next = fmin(next, line.next);
    }
    if (win.configured && (!screen.made || (!screen.frame && empty(screen.fresh))))
        return t;
    if (!empty(screen.unsettled))
        next = fmin(next, screen.settle_at);
    if (win.area_changed)
        next = fmin(next, win.area_changed + 0.3);
    if (screen.latest < 0 && t - born <= 0.5)
        next = fmin(next, born + 0.51);
    return next;
}

int main(int argc, char **argv) {
    if (argc != 3)
        die("SOCKET TITLE expected");
    verbose = getenv("QH_WINDOW_VERBOSE") != NULL;
    in.display = wl_display_connect(argv[1]);
    out.display = wl_display_connect(NULL);
    need(in.display, "socket", "the hidden");
    need(out.display, "WAYLAND_DISPLAY", "the user's");
    wl_registry_add_listener(wl_display_get_registry(in.display), &in_registry, NULL);
    wl_registry_add_listener(wl_display_get_registry(out.display), &out_registry, NULL);
    wl_display_roundtrip(in.display);
    wl_display_roundtrip(out.display);
    need(in.output, "screen", "the hidden");
    need(in.shm, "shared memory", "the hidden");
    need(in.copies, "ext-image-copy-capture", "the hidden");
    need(in.sources, "ext-image-capture-source", "the hidden");
    need(out.compositor, "wl_compositor", "the user's");
    need(out.shm, "shared memory", "the user's");
    need(out.shell, "xdg_wm_base", "the user's");

    struct ext_image_capture_source_v1 *source =
        ext_output_image_capture_source_manager_v1_create_source(in.sources, in.output);
    screen.session = ext_image_copy_capture_manager_v1_create_session(in.copies, source, 0);
    ext_image_copy_capture_session_v1_add_listener(screen.session, &screen_session, NULL);
    if (in.pointers && in.seat) {
        in.mouse = zwlr_virtual_pointer_manager_v1_create_virtual_pointer(in.pointers, in.seat);
        wl_display_roundtrip(in.display);   /* now the seat has a pointer in any case */
        arrow.it = ext_image_copy_capture_manager_v1_create_pointer_cursor_session(
            in.copies, source, wl_seat_get_pointer(in.seat));
        ext_image_copy_capture_cursor_session_v1_add_listener(arrow.it, &arrow_listener, NULL);
        arrow.session = ext_image_copy_capture_cursor_session_v1_get_capture_session(arrow.it);
        ext_image_copy_capture_session_v1_add_listener(arrow.session, &arrow_session, NULL);
    }
    wl_display_roundtrip(in.display);
    if (!screen.next_w || !screen.next_h)
        die("the hidden desktop shows no picture");

    user.xkb = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    const char *names = getenv("QWEN_HANDS_HIDDEN_BACK");
    back_keys(names && *names ? names : "Control_R Pause");
    load_fonts();
    start_drawing();
    xdg_wm_base_add_listener(out.shell, &shell_listener, NULL);
    if (out.seat)
        wl_seat_add_listener(out.seat, &seat_listener, NULL);
    open_window(argv[2]);
    fcntl(0, F_SETFL, fcntl(0, F_GETFL) | O_NONBLOCK);

    born = now();
    struct pollfd fds[3] = {{wl_display_get_fd(in.display), POLLIN, 0},
                            {wl_display_get_fd(out.display), POLLIN, 0}, {0, POLLIN, 0}};
    while (!screen.lost) {
        double t = now();
        if (!screen.made && win.configured)
            make_pictures();
        if (!empty(screen.unsettled) && t >= screen.settle_at) {
            screen.fresh = both(screen.fresh, screen.unsettled);
            screen.unsettled = (struct box){0};
        }
        if (may_draw(t))
            draw();
        /* the next picture is asked for as soon as this one is drawn */
        if (screen.made && !screen.frame && empty(screen.fresh))
            next_picture();
        if (arrow.session && !arrow.frame && arrow.next_w && arrow.format != 0xffffffff)
            next_arrow();
        if (win.area_changed && t - win.area_changed >= 0.3) {
            win.area_changed = 0;
            tell("area\t%d\t%d", win.w, win.h - (win.fullscreen ? 0 : LINE));
        }

        while (wl_display_prepare_read(in.display))
            wl_display_dispatch_pending(in.display);
        while (wl_display_prepare_read(out.display))
            wl_display_dispatch_pending(out.display);
        bool gone = (wl_display_flush(in.display) < 0 && errno != EAGAIN) ||
                    (wl_display_flush(out.display) < 0 && errno != EAGAIN);
        int n = gone ? 0 : poll(fds, 3, (int)clamp(ceil((next_turn() - now()) * 1000), 0, 3600000));
        if (n > 0 && fds[0].revents & POLLIN) wl_display_read_events(in.display);
        else wl_display_cancel_read(in.display);
        if (n > 0 && fds[1].revents & POLLIN) wl_display_read_events(out.display);
        else wl_display_cancel_read(out.display);
        if (gone || wl_display_dispatch_pending(in.display) < 0 || wl_display_dispatch_pending(out.display) < 0)
            break;
        if (n > 0 && ((fds[0].revents | fds[1].revents) & (POLLHUP | POLLERR)))
            break;
        if (n > 0 && fds[2].revents && !listen_())
            break;
    }
    if (verbose && (wl_display_get_error(in.display) || wl_display_get_error(out.display)))
        fprintf(stderr, "qh-window: ended, hidden %d, user's %d\n", wl_display_get_error(in.display),
                wl_display_get_error(out.display));
    return 0;
}
