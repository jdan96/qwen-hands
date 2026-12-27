/* qh-capture: persistent Wayland screen-capture helper for qwen-hands.
 *
 * Capture only: it never sends input events. Uses zwlr_screencopy_manager_v1
 * on one wl_output (QH_CAPTURE_OUTPUT names it; default: the first). Line protocol, stdin -> stdout, one reply per line:
 *
 *   grab X Y W H              -> "ok W H\n" + W*H*3 bytes RGB, or "err MSG\n"
 *   wait X Y W H TIMEOUT_MS   -> "changed\n" | "timeout\n" | "err MSG\n"
 *   where W H                 -> "at X Y\n" | "none\n" | "err MSG\n"
 *
 * where: the pointer on an output of W x H. No protocol tells it, so it is
 * what differs between a copy with the pointer and one without it.
 *
 * wait: a plain copy of the region first primes the damage tracker that niri
 * keeps per screencopy manager, then copy_with_damage blocks until niri sees
 * damage inside the region. Damage whose pixels end up identical to the primed
 * copy is ignored and the wait re-arms, so only real pixel changes count.
 *
 * Debug env: QH_CAPTURE_DEBUG=1 (timings on stderr), QH_CAPTURE_NOPRIME=1 and
 * QH_CAPTURE_NOCMP=1 (turn off priming / pixel compare, for experiments).
 */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include "wlr-screencopy-unstable-v1-client-protocol.h"

/* DRM fourcc codes (wl_shm uses them, except 0/1 for ARGB/XRGB8888) */
#define FOURCC(a, b, c, d) ((uint32_t)(a) | ((uint32_t)(b) << 8) | ((uint32_t)(c) << 16) | ((uint32_t)(d) << 24))
#define F_ABGR8888 FOURCC('A', 'B', '2', '4')
#define F_XBGR8888 FOURCC('X', 'B', '2', '4')
#define F_ARGB2101010 FOURCC('A', 'R', '3', '0')
#define F_XRGB2101010 FOURCC('X', 'R', '3', '0')
#define F_ABGR2101010 FOURCC('A', 'B', '3', '0')
#define F_XBGR2101010 FOURCC('X', 'B', '3', '0')
#define F_RGB888 FOURCC('R', 'G', '2', '4')
#define F_BGR888 FOURCC('B', 'G', '2', '4')

static struct wl_display *display;
static struct wl_shm *shm;
static struct wl_output *output;
static uint32_t mgr_name, mgr_version;
static struct zwlr_screencopy_manager_v1 *grab_mgr, *wait_mgr;
static int debug, noprime, nocmp;
/* QH_CAPTURE_STRIP_KB=N splits grabs into strips of about N KiB, requested
 * together. Off by default: on niri 26.04 + NVIDIA one piece was faster. */
static uint64_t strip_bytes = 0;

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

static void dbg(const char *fmt, ...) {
    if (!debug) return;
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "qh-capture: ");
    vfprintf(stderr, fmt, ap);
    fputc('\n', stderr);
    va_end(ap);
}

/* ---------- registry ---------- */

/* Every output is bound; QH_CAPTURE_OUTPUT (a name such as "DP-5") picks
 * one once the names have arrived, else the first is used. */
#define MAX_OUTPUTS 16
static struct wl_output *outputs[MAX_OUTPUTS];
static char output_names[MAX_OUTPUTS][64];
static int32_t output_turned[MAX_OUTPUTS];
static int n_outputs;

static void out_geometry(void *d, struct wl_output *o, int32_t x, int32_t y,
                         int32_t pw, int32_t ph, int32_t sp, const char *make,
                         const char *model, int32_t tr) {
    output_turned[(intptr_t)d] = tr;
}
static void out_mode(void *d, struct wl_output *o, uint32_t f, int32_t w,
                     int32_t h, int32_t r) {}
static void out_done(void *d, struct wl_output *o) {}
static void out_scale(void *d, struct wl_output *o, int32_t f) {}
static void out_name(void *d, struct wl_output *o, const char *name) {
    int i = (int)(intptr_t)d;
    snprintf(output_names[i], sizeof output_names[i], "%s", name);
}
static void out_description(void *d, struct wl_output *o, const char *s) {}
static const struct wl_output_listener out_listener = {
    out_geometry, out_mode, out_done, out_scale, out_name, out_description};

static void reg_global(void *d, struct wl_registry *reg, uint32_t name,
                       const char *iface, uint32_t version) {
    if (!strcmp(iface, wl_shm_interface.name))
        shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
    else if (!strcmp(iface, wl_output_interface.name) && n_outputs < MAX_OUTPUTS) {
        int i = n_outputs++;
        outputs[i] = wl_registry_bind(reg, name, &wl_output_interface,
                                      version < 4 ? version : 4);
        wl_output_add_listener(outputs[i], &out_listener, (void *)(intptr_t)i);
    }
    else if (!strcmp(iface, zwlr_screencopy_manager_v1_interface.name)) {
        mgr_name = name;
        mgr_version = version < 3 ? version : 3;
    }
}
static void reg_remove(void *d, struct wl_registry *r, uint32_t n) {}
static const struct wl_registry_listener reg_listener = {reg_global, reg_remove};

/* ---------- shm buffers ---------- */

#define MAX_STRIPS 32

/* n wl_buffers holding the horizontal strips of one region, each in its own
 * memfd (niri rejects shm buffers that do not start at offset 0 of a pool of
 * exactly their size). */
struct shmbuf {
    struct wl_buffer *bufs[MAX_STRIPS];
    void *data[MAX_STRIPS];
    uint32_t heights[MAX_STRIPS];
    int n;
    uint32_t fmt, w, h, stride;
};

static void shmbuf_free(struct shmbuf *b) {
    for (int i = 0; i < b->n; i++) {
        if (b->bufs[i]) wl_buffer_destroy(b->bufs[i]);
        if (b->data[i]) munmap(b->data[i], (size_t)b->stride * b->heights[i]);
    }
    memset(b, 0, sizeof *b);
}

static int shmbuf_ensure(struct shmbuf *b, uint32_t fmt, uint32_t w, uint32_t stride,
                         int n, const uint32_t *heights) {
    if (b->n == n && b->fmt == fmt && b->w == w && b->stride == stride &&
        !memcmp(b->heights, heights, n * sizeof *heights))
        return 0;
    shmbuf_free(b);
    b->fmt = fmt; b->w = w; b->stride = stride;
    for (int i = 0; i < n; i++) {
        size_t size = (size_t)stride * heights[i];
        b->n = i + 1;
        b->heights[i] = heights[i];
        b->h += heights[i];
        int fd = memfd_create("qh-capture", MFD_CLOEXEC);
        if (fd < 0) { shmbuf_free(b); return -1; }
        void *data = MAP_FAILED;
        if (ftruncate(fd, size) == 0)
            data = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (data == MAP_FAILED) { close(fd); shmbuf_free(b); return -1; }
        b->data[i] = data;
        struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, size);
        b->bufs[i] = wl_shm_pool_create_buffer(pool, 0, w, heights[i], stride, fmt);
        wl_shm_pool_destroy(pool);
        close(fd);
    }
    return 0;
}

static int fmt_supported(uint32_t f) {
    switch (f) {
    case WL_SHM_FORMAT_ARGB8888: case WL_SHM_FORMAT_XRGB8888:
    case F_ABGR8888: case F_XBGR8888:
    case F_ARGB2101010: case F_XRGB2101010:
    case F_ABGR2101010: case F_XBGR2101010:
    case F_RGB888: case F_BGR888:
        return 1;
    }
    return 0;
}

/* ---------- frames ---------- */

struct frame {
    struct zwlr_screencopy_frame_v1 *obj;
    int have_buffer, buffer_done, ready, failed;
    uint32_t fmt, w, h, stride, flags;
    int ndamage;
    uint64_t damage_area;
};

static void f_buffer(void *data, struct zwlr_screencopy_frame_v1 *f, uint32_t fmt,
                     uint32_t w, uint32_t h, uint32_t stride) {
    struct frame *fr = data;
    if (fr->have_buffer || !fmt_supported(fmt)) return;
    fr->have_buffer = 1;
    fr->fmt = fmt; fr->w = w; fr->h = h; fr->stride = stride;
}
static void f_flags(void *data, struct zwlr_screencopy_frame_v1 *f, uint32_t flags) {
    ((struct frame *)data)->flags = flags;
}
static void f_ready(void *data, struct zwlr_screencopy_frame_v1 *f, uint32_t a, uint32_t b, uint32_t c) {
    ((struct frame *)data)->ready = 1;
}
static void f_failed(void *data, struct zwlr_screencopy_frame_v1 *f) {
    ((struct frame *)data)->failed = 1;
}
static void f_damage(void *data, struct zwlr_screencopy_frame_v1 *f, uint32_t x, uint32_t y,
                     uint32_t w, uint32_t h) {
    struct frame *fr = data;
    fr->ndamage++;
    fr->damage_area += (uint64_t)w * h;
    dbg("damage %u,%u %ux%u", x, y, w, h);
}
static void f_dmabuf(void *data, struct zwlr_screencopy_frame_v1 *f, uint32_t fmt, uint32_t w, uint32_t h) {}
static void f_buffer_done(void *data, struct zwlr_screencopy_frame_v1 *f) {
    ((struct frame *)data)->buffer_done = 1;
}
static const struct zwlr_screencopy_frame_v1_listener frame_listener = {
    f_buffer, f_flags, f_ready, f_failed, f_damage, f_dmabuf, f_buffer_done,
};

/* Dispatch Wayland events until *flag (or *flag2) is set or the deadline passes.
 * deadline < 0 means no deadline. Returns 1 when a flag is set, 0 on timeout,
 * -1 on connection error. */
static int dispatch_until(int *flag, int *flag2, double deadline) {
    int fd = wl_display_get_fd(display);
    while (!*flag && !(flag2 && *flag2)) {
        while (wl_display_prepare_read(display) != 0)
            if (wl_display_dispatch_pending(display) < 0) return -1;
        if (*flag || (flag2 && *flag2)) { wl_display_cancel_read(display); break; }
        if (wl_display_flush(display) < 0 && errno != EAGAIN) {
            wl_display_cancel_read(display);
            return -1;
        }
        int timeout = -1;
        if (deadline >= 0) {
            double rem = deadline - now_ms();
            if (rem <= 0) { wl_display_cancel_read(display); return 0; }
            timeout = (int)rem + 1;
        }
        struct pollfd p = {fd, POLLIN, 0};
        int r = poll(&p, 1, timeout);
        if (r > 0) {
            if (wl_display_read_events(display) < 0) return -1;
        } else {
            wl_display_cancel_read(display);
            if (r < 0 && errno != EINTR) return -1;
        }
        if (wl_display_dispatch_pending(display) < 0) return -1;
    }
    return 1;
}

/* Start a frame for the region and wait for its buffer parameters. */
static const char *frame_start(struct frame *fr, struct zwlr_screencopy_manager_v1 *mgr,
                               int x, int y, int w, int h) {
    memset(fr, 0, sizeof *fr);
    fr->obj = zwlr_screencopy_manager_v1_capture_output_region(mgr, 0, output, x, y, w, h);
    zwlr_screencopy_frame_v1_add_listener(fr->obj, &frame_listener, fr);
    int *done = mgr_version >= 3 ? &fr->buffer_done : &fr->have_buffer;
    if (dispatch_until(done, &fr->failed, -1) < 0) return "wayland connection lost";
    if (fr->failed) return "capture failed (region outside output?)";
    if (!fr->have_buffer) return "no supported shm format";
    return NULL;
}

static void frame_end(struct frame *fr) {
    if (fr->obj) zwlr_screencopy_frame_v1_destroy(fr->obj);
    fr->obj = NULL;
}

static int with_pointer;  /* draw it into the copies of copy_region() */

/* Plain copy of a region into buf, split into n horizontal strips that are
 * requested together (niri copies big regions much slower in one piece).
 * frs must hold n frames; returns NULL or an error message, *n_out = strips. */
static const char *copy_region(struct zwlr_screencopy_manager_v1 *mgr, struct shmbuf *buf,
                               struct frame *frs, int n, int *n_out, int x, int y, int w, int h) {
    if (n < 1) n = 1;
    if (n > MAX_STRIPS) n = MAX_STRIPS;
    if (n > h) n = h;
    int sh = (h + n - 1) / n;
    n = (h + sh - 1) / sh;
    *n_out = n;
    for (int i = 0; i < n; i++) {
        struct frame *fr = &frs[i];
        memset(fr, 0, sizeof *fr);
        int hh = h - i * sh < sh ? h - i * sh : sh;
        fr->obj = zwlr_screencopy_manager_v1_capture_output_region(mgr, with_pointer, output, x, y + i * sh, w, hh);
        zwlr_screencopy_frame_v1_add_listener(fr->obj, &frame_listener, fr);
    }
    const char *e = NULL;
    uint32_t heights[MAX_STRIPS] = {0};
    for (int i = 0; i < n && !e; i++) {
        struct frame *fr = &frs[i];
        int *done = mgr_version >= 3 ? &fr->buffer_done : &fr->have_buffer;
        if (dispatch_until(done, &fr->failed, -1) < 0) e = "wayland connection lost";
        else if (fr->failed) e = "capture failed (region outside output?)";
        else if (!fr->have_buffer) e = "no supported shm format";
        else if (fr->fmt != frs[0].fmt || fr->stride != frs[0].stride || fr->w != frs[0].w)
            e = "strips got different buffer formats";
        heights[i] = fr->h;
    }
    if (!e && shmbuf_ensure(buf, frs[0].fmt, frs[0].w, frs[0].stride, n, heights) < 0)
        e = "shm allocation failed";
    if (!e) {
        for (int i = 0; i < n; i++) zwlr_screencopy_frame_v1_copy(frs[i].obj, buf->bufs[i]);
        for (int i = 0; i < n && !e; i++) {
            if (dispatch_until(&frs[i].ready, &frs[i].failed, -1) < 0) e = "wayland connection lost";
            else if (frs[i].failed) e = "copy failed";
        }
    }
    for (int i = 0; i < n; i++) frame_end(&frs[i]);
    return e;
}

/* ---------- pixel conversion ---------- */

/* Convert the pool to packed RGB; each strip may carry its own Y_INVERT flag. */
static void to_rgb(const struct shmbuf *b, const struct frame *frs, uint8_t *out) {
    uint32_t w = b->w, h = b->h, top = 0;
    int strip = 0;
    for (uint32_t row = 0; row < h; row++) {
        if (row >= top + b->heights[strip]) top += b->heights[strip++];
        uint32_t r = row - top, sh = b->heights[strip];
        if (frs[strip].flags & ZWLR_SCREENCOPY_FRAME_V1_FLAGS_Y_INVERT) r = sh - 1 - r;
        const uint8_t *s = (const uint8_t *)b->data[strip] + (size_t)r * b->stride;
        uint8_t *d = out + (size_t)row * w * 3;
        switch (b->fmt) {
        case WL_SHM_FORMAT_ARGB8888: case WL_SHM_FORMAT_XRGB8888: { /* bytes B G R X */
            uint32_t i = 0;
            /* 4 pixels per step: 4 word loads, 3 word stores */
            for (; i + 4 <= w; i += 4, s += 16, d += 12) {
                uint32_t p0, p1, p2, p3;
                memcpy(&p0, s, 4); memcpy(&p1, s + 4, 4); memcpy(&p2, s + 8, 4); memcpy(&p3, s + 12, 4);
                p0 = __builtin_bswap32(p0) >> 8; p1 = __builtin_bswap32(p1) >> 8; /* -> 00BBGGRR */
                p2 = __builtin_bswap32(p2) >> 8; p3 = __builtin_bswap32(p3) >> 8;
                uint32_t o0 = p0 | p1 << 24, o1 = p1 >> 8 | p2 << 16, o2 = p2 >> 16 | p3 << 8;
                memcpy(d, &o0, 4); memcpy(d + 4, &o1, 4); memcpy(d + 8, &o2, 4);
            }
            for (; i < w; i++, s += 4, d += 3) { d[0] = s[2]; d[1] = s[1]; d[2] = s[0]; }
            break;
        }
        case F_ABGR8888: case F_XBGR8888: /* bytes R G B X */
            for (uint32_t i = 0; i < w; i++, s += 4, d += 3) { d[0] = s[0]; d[1] = s[1]; d[2] = s[2]; }
            break;
        case F_BGR888: /* bytes R G B */
            memcpy(d, s, (size_t)w * 3);
            break;
        case F_RGB888: /* bytes B G R */
            for (uint32_t i = 0; i < w; i++, s += 3, d += 3) { d[0] = s[2]; d[1] = s[1]; d[2] = s[0]; }
            break;
        default: { /* 10-bit formats, little-endian 32-bit words */
            int bgr = b->fmt == F_ABGR2101010 || b->fmt == F_XBGR2101010;
            for (uint32_t i = 0; i < w; i++, s += 4, d += 3) {
                uint32_t v = (uint32_t)s[0] | (uint32_t)s[1] << 8 | (uint32_t)s[2] << 16 | (uint32_t)s[3] << 24;
                uint8_t hi = (v >> 22) & 0xff, mid = (v >> 12) & 0xff, lo = (v >> 2) & 0xff;
                d[0] = bgr ? lo : hi; d[1] = mid; d[2] = bgr ? hi : lo;
            }
        }
        }
    }
}

/* Compare two buffers of the same geometry; X/padding bytes are ignored for
 * 8888 formats by masking. Returns 1 when pixels differ. */
static int pixels_differ(const struct shmbuf *a, const struct shmbuf *b) {
    size_t rowbytes = (size_t)a->w * (a->fmt == F_RGB888 || a->fmt == F_BGR888 ? 3 : 4);
    for (uint32_t y = 0; y < a->h; y++) {
        const uint8_t *pa = (const uint8_t *)a->data[0] + (size_t)y * a->stride;
        const uint8_t *pb = (const uint8_t *)b->data[0] + (size_t)y * b->stride;
        if (memcmp(pa, pb, rowbytes) == 0) continue;
        if (rowbytes != (size_t)a->w * 4) return 1;
        const uint32_t *wa = (const uint32_t *)pa, *wb = (const uint32_t *)pb;
        uint32_t mask = (a->fmt == F_ARGB2101010 || a->fmt == F_XRGB2101010 ||
                         a->fmt == F_ABGR2101010 || a->fmt == F_XBGR2101010) ? 0x3fffffff : 0x00ffffff;
        for (uint32_t i = 0; i < a->w; i++)
            if ((wa[i] ^ wb[i]) & mask) return 1;
    }
    return 0;
}

/* ---------- commands ---------- */

static struct shmbuf grab_buf, ref_buf, cur_buf;
static uint8_t *rgb;
static size_t rgb_cap;

static void reply_err(const char *msg) {
    printf("err %s\n", msg);
    fflush(stdout);
}

static int check_rect(int x, int y, int w, int h) {
    if (w <= 0 || h <= 0 || x < 0 || y < 0) { reply_err("bad rect"); return 0; }
    return 1;
}

static void cmd_grab(int x, int y, int w, int h) {
    if (!check_rect(x, y, w, h)) return;
    double t0 = now_ms();
    static struct frame frs[MAX_STRIPS];
    int n;
    /* strips of at most strip_bytes, estimated at 4 bytes/pixel */
    int want = strip_bytes ? (int)(((uint64_t)w * h * 4 + strip_bytes - 1) / strip_bytes) : 1;
    const char *e = copy_region(grab_mgr, &grab_buf, frs, want, &n, x, y, w, h);
    if (e) { reply_err(e); return; }
    double t1 = now_ms();
    size_t need = (size_t)grab_buf.w * grab_buf.h * 3;
    if (need > rgb_cap) {
        free(rgb);
        rgb = malloc(need);
        rgb_cap = rgb ? need : 0;
        if (!rgb) { reply_err("out of memory"); return; }
    }
    to_rgb(&grab_buf, frs, rgb);
    double t2 = now_ms();
    printf("ok %u %u\n", grab_buf.w, grab_buf.h);
    fwrite(rgb, 1, need, stdout);
    fflush(stdout);
    dbg("grab %dx%d strips=%d fmt=%#x copy=%.2fms convert=%.2fms write=%.2fms", w, h, n, grab_buf.fmt,
        t1 - t0, t2 - t1, now_ms() - t2);
}

static void cmd_wait(int x, int y, int w, int h, int timeout_ms) {
    if (!check_rect(x, y, w, h)) return;
    if (timeout_ms < 0) timeout_ms = 0;
    double t0 = now_ms(), deadline = t0 + timeout_ms;
    struct frame fr;
    const char *e;
    int have_ref = 0;
    if (!noprime) {
        /* A plain copy through the same manager updates niri's damage tracker
         * for this region, so later damage is relative to "now". */
        int n;
        e = copy_region(wait_mgr, &ref_buf, &fr, 1, &n, x, y, w, h);
        if (e) { reply_err(e); return; }
        have_ref = !nocmp;
        dbg("wait prime %.2fms", now_ms() - t0);
    }
    for (int rearm = 0;; rearm++) {
        e = frame_start(&fr, wait_mgr, x, y, w, h);
        if (e) { frame_end(&fr); reply_err(e); return; }
        if (shmbuf_ensure(&cur_buf, fr.fmt, fr.w, fr.stride, 1, &fr.h) < 0) {
            frame_end(&fr);
            reply_err("shm allocation failed");
            return;
        }
        zwlr_screencopy_frame_v1_copy_with_damage(fr.obj, cur_buf.bufs[0]);
        int r = dispatch_until(&fr.ready, &fr.failed, deadline);
        frame_end(&fr);
        if (r < 0) { reply_err("wayland connection lost"); return; }
        if (r == 0) {
            dbg("wait timeout after %.1fms (%d identical-pixel damages ignored)", now_ms() - t0, rearm);
            printf("timeout\n");
            fflush(stdout);
            return;
        }
        if (fr.failed) { reply_err("copy failed"); return; }
        dbg("wait ready after %.1fms: %d damage rects, area %llu", now_ms() - t0, fr.ndamage,
            (unsigned long long)fr.damage_area);
        if (have_ref && ref_buf.fmt == cur_buf.fmt && ref_buf.w == cur_buf.w &&
            ref_buf.h == cur_buf.h && !pixels_differ(&ref_buf, &cur_buf)) {
            dbg("damage without pixel change, re-arming");
            continue;
        }
        printf("changed\n");
        fflush(stdout);
        return;
    }
}

/* ---------- where the pointer is ---------- */

#define CELL 16        /* differing pixels are gathered in squares of this size */
#define POINTER_MAX 12 /* and a pointer is at most so many squares wide or high */

static uint32_t pixel(const struct shmbuf *b, const struct frame *fr, uint32_t x, uint32_t y) {
    if (fr->flags & ZWLR_SCREENCOPY_FRAME_V1_FLAGS_Y_INVERT) y = b->h - 1 - y;
    uint32_t v;
    memcpy(&v, (const uint8_t *)b->data[0] + (size_t)y * b->stride + (size_t)x * 4, 4);
    return v;
}

/* Clearly another colour? The soft shadow around a pointer is not. */
static int other(uint32_t a, uint32_t b, int ten) {
    int bits = ten ? 10 : 8, max = ten ? 1023 : 255;
    for (int i = 0; i < 3; i++)
        if (abs((int)(a >> i * bits & max) - (int)(b >> i * bits & max)) > max / 5) return 1;
    return 0;
}

/* pairs copies with and without the pointer. What differs may also be a film
 * or a button that just lit up; with two pairs only what differs in both and
 * is exactly the same whenever the pointer is there counts. Returns 1 when
 * found, and in *sure whether nothing else differed. */
static int find_pointer(struct shmbuf *b, struct frame *f, int pairs, double *px, double *py, int *sure) {
    uint32_t w = b[0].w, h = b[0].h;
    int cw = (w + CELL - 1) / CELL, ch = (h + CELL - 1) / CELL, best = 0;
    int ten = b[0].fmt == F_ARGB2101010 || b[0].fmt == F_XRGB2101010 ||
              b[0].fmt == F_ABGR2101010 || b[0].fmt == F_XBGR2101010;
    int *count = calloc((size_t)cw * ch, sizeof *count), *todo = malloc((size_t)cw * ch * sizeof *todo);
    uint8_t *mark = calloc(w, h);
    if (!count || !todo || !mark) { free(count); free(todo); free(mark); return 0; }
    for (uint32_t y = 0; y < h; y++) {
        uint32_t row = f[0].flags & ZWLR_SCREENCOPY_FRAME_V1_FLAGS_Y_INVERT ? h - 1 - y : y;
        if (!memcmp((uint8_t *)b[0].data[0] + (size_t)row * b[0].stride,
                    (uint8_t *)b[1].data[0] + (size_t)row * b[1].stride, (size_t)w * 4)) continue;
        for (uint32_t x = 0; x < w; x++) {
            uint32_t without = pixel(&b[0], &f[0], x, y), with = pixel(&b[1], &f[1], x, y);
            if (!other(without, with, ten)) continue;
            if (pairs > 1 && (((with ^ pixel(&b[3], &f[3], x, y)) & (ten ? 0x3fffffff : 0xffffff)) ||
                              !other(with, pixel(&b[2], &f[2], x, y), ten))) continue;
            mark[(size_t)y * w + x] = 1;
            count[y / CELL * cw + x / CELL]++;
        }
    }
    *sure = 1;
    for (int start = 0; start < cw * ch; start++) {
        if (count[start] <= 0) continue;
        int n = 0, sum = 0, x0 = cw, x1 = 0, y0 = ch, y1 = 0;
        todo[n++] = start;
        sum += count[start];
        count[start] = -1;
        for (int i = 0; i < n; i++) {
            int cx = todo[i] % cw, cy = todo[i] / cw;
            if (cx < x0) x0 = cx;
            if (cx > x1) x1 = cx;
            if (cy < y0) y0 = cy;
            if (cy > y1) y1 = cy;
            for (int dy = -1; dy <= 1; dy++)
                for (int dx = -1; dx <= 1; dx++) {
                    int nx = cx + dx, ny = cy + dy;
                    if (nx < 0 || ny < 0 || nx >= cw || ny >= ch || count[ny * cw + nx] <= 0) continue;
                    sum += count[ny * cw + nx];
                    count[ny * cw + nx] = -1;
                    todo[n++] = ny * cw + nx;
                }
        }
        if (best || x1 - x0 >= POINTER_MAX / 3 || y1 - y0 >= POINTER_MAX / 3) *sure = 0;
        if (x1 - x0 >= POINTER_MAX || y1 - y0 >= POINTER_MAX || sum <= best || sum < 12) continue;
        best = sum;
        /* the exact box, and its highest row: the tip of an arrow or of a hand */
        int left = w, right = -1, top = -1, bottom = 0, tl = w, tr = -1;
        for (int y = y0 * CELL; y < (y1 + 1) * CELL && y < (int)h; y++)
            for (int x = x0 * CELL; x < (x1 + 1) * CELL && x < (int)w; x++) {
                if (!mark[(size_t)y * w + x]) continue;
                if (top < 0) top = y;
                bottom = y;
                if (x < left) left = x;
                if (x > right) right = x;
                if (y <= top + 1) {
                    if (x < tl) tl = x;
                    if (x > tr) tr = x;
                }
            }
        if ((tr - tl + 1) * 10 > (right - left + 1) * 6) {  /* a text bar or a cross: its middle */
            *px = (left + right) / 2.0;
            *py = (top + bottom) / 2.0;
        } else {
            *px = (tl + tr) / 2.0;
            *py = top;
        }
        dbg("pointer box %d,%d %dx%d, %d pixels", left, top, right - left + 1, bottom - top + 1, sum);
    }
    free(count); free(todo); free(mark);
    return best > 0;
}

static void cmd_where(int w, int h) {
    static struct shmbuf bufs[4];
    static struct frame frs[4];
    const char *e = NULL;
    double t0 = now_ms(), x = 0, y = 0;
    int found = 0, sure = 0, n;
    if (!check_rect(0, 0, w, h)) return;
    for (int pairs = 1; pairs <= 2 && !e; pairs++) {
        for (int i = 2 * pairs - 2; i < 2 * pairs && !e; i++) {
            with_pointer = i % 2;
            e = copy_region(grab_mgr, &bufs[i], &frs[i], 1, &n, 0, 0, w, h);
        }
        with_pointer = 0;
        if (!e && (bufs[0].stride < bufs[0].w * 4 || bufs[0].fmt != bufs[1].fmt ||
                   bufs[0].h != bufs[1].h || bufs[0].stride != bufs[1].stride ||
                   frs[0].flags != frs[1].flags))
            e = "unexpected buffer format";
        if (e) break;
        for (int i = 0; i < n_outputs; i++)  /* a nested niri is upside down */
            if (outputs[i] == output && output_turned[i] == WL_OUTPUT_TRANSFORM_FLIPPED_180)
                for (int k = 2 * pairs - 2; k < 2 * pairs; k++)
                    frs[k].flags ^= ZWLR_SCREENCOPY_FRAME_V1_FLAGS_Y_INVERT;
        found = find_pointer(bufs, frs, pairs, &x, &y, &sure);
        dbg("where: %d pair(s), %.1f ms", pairs, now_ms() - t0);
        if (sure) break;  /* nothing else moves on most screens */
    }
    if (e) reply_err(e);
    else {
        if (found) printf("at %.1f %.1f\n", x * w / bufs[0].w, y * h / bufs[0].h);
        else printf("none\n");
        fflush(stdout);
    }
    for (int i = 0; i < 4; i++) shmbuf_free(&bufs[i]);
}

int main(void) {
    debug = getenv("QH_CAPTURE_DEBUG") && *getenv("QH_CAPTURE_DEBUG") == '1';
    noprime = getenv("QH_CAPTURE_NOPRIME") && *getenv("QH_CAPTURE_NOPRIME") == '1';
    nocmp = getenv("QH_CAPTURE_NOCMP") && *getenv("QH_CAPTURE_NOCMP") == '1';
    if (getenv("QH_CAPTURE_STRIP_KB") && atoi(getenv("QH_CAPTURE_STRIP_KB")) > 0)
        strip_bytes = (uint64_t)atoi(getenv("QH_CAPTURE_STRIP_KB")) << 10;
    display = wl_display_connect(NULL);
    if (!display) {
        fprintf(stderr, "qh-capture: cannot connect to WAYLAND_DISPLAY\n");
        return 1;
    }
    struct wl_registry *reg = wl_display_get_registry(display);
    wl_registry_add_listener(reg, &reg_listener, NULL);
    wl_display_roundtrip(display);
    wl_display_roundtrip(display);  /* the outputs' names */
    if (n_outputs) {
        const char *want = getenv("QH_CAPTURE_OUTPUT");
        output = outputs[0];
        for (int i = 0; want && *want && i < n_outputs; i++)
            if (!strcmp(output_names[i], want)) output = outputs[i];
        dbg("%d output(s), using %s", n_outputs,
            output == outputs[0] ? output_names[0] : want);
    }
    if (!mgr_name || !shm || !output) {
        fprintf(stderr, "qh-capture: compositor lacks zwlr_screencopy_manager_v1, wl_shm or wl_output\n");
        return 1;
    }
    /* Two manager instances: niri keeps one damage tracker per manager, so
     * grabs never disturb the state used by wait. */
    grab_mgr = wl_registry_bind(reg, mgr_name, &zwlr_screencopy_manager_v1_interface, mgr_version);
    wait_mgr = wl_registry_bind(reg, mgr_name, &zwlr_screencopy_manager_v1_interface, mgr_version);
    wl_display_roundtrip(display);

    char line[256];
    while (fgets(line, sizeof line, stdin)) {
        char cmd[16];
        int x, y, w, h, t;
        int n = sscanf(line, "%15s %d %d %d %d %d", cmd, &x, &y, &w, &h, &t);
        if (n <= 0) continue;
        if (!strcmp(cmd, "grab") && n == 5) cmd_grab(x, y, w, h);
        else if (!strcmp(cmd, "wait") && n == 6) cmd_wait(x, y, w, h, t);
        else if (!strcmp(cmd, "where") && n == 3) cmd_where(x, y);
        else reply_err("usage: grab X Y W H | wait X Y W H TIMEOUT_MS | where W H");
        if (wl_display_get_error(display)) {
            fprintf(stderr, "qh-capture: wayland error %d\n", wl_display_get_error(display));
            return 1;
        }
    }
    return 0;
}
