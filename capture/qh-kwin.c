/* qh-kwin: persistent helper for qwen-hands on KDE Plasma (KWin 6).
 * Pictures come from org.kde.KWin.ScreenShot2 and window data from small
 * KWin scripts, both over D-Bus. It never sends input events.
 *
 * Same line protocol as qh-capture, stdin -> stdout, one reply per line:
 *   grab X Y W H             ok W H\n + W*H*3 bytes RGB | err MSG
 *   wait X Y W H TIMEOUT_MS  changed | timeout | err MSG
 *   pointer X Y W H          shown | hidden | err MSG
 *   script PATH              data N\n + N bytes | err MSG
 * A script answers with callDBus(QH_DEST, "/qh", "qh.Reply", "Reply", TEXT);
 * QH_DEST is defined for it.
 *
 * KWin only lets programs named in a .desktop file with
 * X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2 take pictures;
 * install.sh writes one for this binary.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <systemd/sd-bus.h>
#include <time.h>
#include <unistd.h>

static sd_bus *bus;
static char *reply_text;
static int n_script;

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

static void reply_err(const char *msg) {
    printf("err ");
    for (; *msg; msg++) putchar(*msg == '\n' ? ' ' : *msg);
    putchar('\n');
    fflush(stdout);
}

struct frame { uint8_t *rgb; uint32_t w, h; };

/* 32-bit QImage formats: 4-6 blue first in memory, 16-18 red first,
 * 19-20 ten bits per colour with red lowest, 21-22 with blue lowest. */
static int format_kind(uint32_t f) {
    return f >= 4 && f <= 6 ? 1 : f >= 16 && f <= 18 ? 2
         : f == 19 || f == 20 ? 3 : f == 21 || f == 22 ? 4 : 0;
}
static int grab(int x, int y, int w, int h, int cursor, struct frame *f, char *err, size_t errn) {
    sd_bus_error e = SD_BUS_ERROR_NULL;
    sd_bus_message *m = NULL, *r = NULL;
    uint32_t width = 0, height = 0, stride = 0, format = 0;
    uint8_t *raw = NULL;
    int p[2], rc = -1, k;
    if (pipe2(p, O_CLOEXEC) < 0) { snprintf(err, errn, "pipe failed"); return -1; }
    fcntl(p[1], F_SETPIPE_SZ, 1 << 20);
    k = sd_bus_message_new_method_call(bus, &m, "org.kde.KWin",
            "/org/kde/KWin/ScreenShot2", "org.kde.KWin.ScreenShot2", "CaptureArea");
    if (k >= 0)
        k = sd_bus_message_append(m, "iiuua{sv}h", x, y, (uint32_t)w, (uint32_t)h,
                2, "native-resolution", "b", 0, "include-cursor", "b", cursor, p[1]);
    if (k >= 0) k = sd_bus_call(bus, m, 5000000, &e, &r);
    close(p[1]);
    sd_bus_message_unref(m); /* drops our copy of the write end */
    if (k < 0) {
        snprintf(err, errn, "%s", e.message ? e.message : strerror(-k));
        goto out;
    }
    if (sd_bus_message_enter_container(r, 'a', "{sv}") < 0) goto bad;
    while (sd_bus_message_enter_container(r, 'e', "sv") > 0) {
        const char *key, *sig;
        char type;
        uint32_t v = 0;
        if (sd_bus_message_read(r, "s", &key) < 0) goto bad;
        if (sd_bus_message_peek_type(r, &type, &sig) < 0) goto bad;
        if (sig && !strcmp(sig, "u")) {
            if (sd_bus_message_read(r, "v", "u", &v) < 0) goto bad;
            if (!strcmp(key, "width")) width = v;
            else if (!strcmp(key, "height")) height = v;
            else if (!strcmp(key, "stride")) stride = v;
            else if (!strcmp(key, "format")) format = v;
        } else if (sd_bus_message_skip(r, "v") < 0) goto bad;
        sd_bus_message_exit_container(r);
    }
    if (!width || !height || width > 32768 || height > 32768 || stride < width * 4) goto bad;
    int kind = format_kind(format);
    if (!kind) {
        snprintf(err, errn, "unsupported picture format %u", format);
        goto out;
    }
    size_t need = (size_t)stride * height, got = 0;
    raw = malloc(need);
    f->rgb = malloc((size_t)width * height * 3);
    if (!raw || !f->rgb) { snprintf(err, errn, "out of memory"); goto out; }
    double end = now_ms() + 4000;
    while (got < need) {
        struct pollfd pf = {p[0], POLLIN, 0};
        int left = (int)(end - now_ms());
        if (left <= 0 || poll(&pf, 1, left) <= 0) break;
        ssize_t n = read(p[0], raw + got, need - got);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        got += n;
    }
    if (got < need) { snprintf(err, errn, "the picture was cut short"); goto out; }
    uint8_t *o = f->rgb;
    for (uint32_t row = 0; row < height; row++) {
        const uint8_t *s = raw + (size_t)row * stride;
        for (uint32_t c = 0; c < width; c++, s += 4, o += 3) {
            if (kind == 1) { o[0] = s[2]; o[1] = s[1]; o[2] = s[0]; }
            else if (kind == 2) { o[0] = s[0]; o[1] = s[1]; o[2] = s[2]; }
            else {
                uint32_t v;
                memcpy(&v, s, 4);
                uint8_t lo = v >> 2, mid = v >> 12, hi = v >> 22;
                o[0] = kind == 3 ? lo : hi; o[1] = mid; o[2] = kind == 3 ? hi : lo;
            }
        }
    }
    f->w = width; f->h = height;
    rc = 0;
    goto out;
bad:
    snprintf(err, errn, "unexpected answer from KWin");
out:
    if (rc < 0) { free(f->rgb); f->rgb = NULL; }
    free(raw);
    close(p[0]);
    sd_bus_message_unref(r);
    sd_bus_error_free(&e);
    return rc;
}

static void cmd_grab(int x, int y, int w, int h) {
    struct frame f = {0};
    char err[256];
    if (grab(x, y, w, h, 0, &f, err, sizeof err) < 0) { reply_err(err); return; }
    printf("ok %u %u\n", f.w, f.h);
    fwrite(f.rgb, 1, (size_t)f.w * f.h * 3, stdout);
    fflush(stdout);
    free(f.rgb);
}

/* KWin offers no damage events here: compare pictures every ~30 ms. */
static void cmd_wait(int x, int y, int w, int h, int timeout) {
    struct frame a = {0}, b = {0};
    char err[256];
    double end = now_ms() + timeout;
    if (grab(x, y, w, h, 0, &a, err, sizeof err) < 0) { reply_err(err); return; }
    const char *answer = "timeout";
    while (now_ms() < end) {
        double left = end - now_ms();
        usleep((useconds_t)((left < 30 ? left : 30) * 1000));
        if (grab(x, y, w, h, 0, &b, err, sizeof err) < 0) { free(a.rgb); reply_err(err); return; }
        int same = a.w == b.w && a.h == b.h && !memcmp(a.rgb, b.rgb, (size_t)a.w * a.h * 3);
        free(b.rgb);
        b.rgb = NULL;
        if (!same) { answer = "changed"; break; }
    }
    free(a.rgb);
    puts(answer);
    fflush(stdout);
}

/* Is the pointer drawn inside this rectangle? A program can hide it over its
 * own window (KDE's text editors do while someone types), and KWin does not
 * say so: compare a picture with the pointer to one without. */
static void cmd_pointer(int x, int y, int w, int h) {
    struct frame a = {0}, b = {0};
    char err[256];
    if (grab(x, y, w, h, 0, &a, err, sizeof err) < 0 ||
        grab(x, y, w, h, 1, &b, err, sizeof err) < 0) reply_err(err);
    else {
        int same = a.w == b.w && a.h == b.h && !memcmp(a.rgb, b.rgb, (size_t)a.w * a.h * 3);
        puts(same ? "hidden" : "shown");
        fflush(stdout);
    }
    free(a.rgb);
    free(b.rgb);
}

static int on_reply(sd_bus_message *m, void *d, sd_bus_error *e) {
    const char *s;
    if (sd_bus_message_read(m, "s", &s) >= 0) {
        free(reply_text);
        reply_text = strdup(s);
    }
    return sd_bus_reply_method_return(m, "");
}
static const sd_bus_vtable vtable[] = {
    SD_BUS_VTABLE_START(0),
    SD_BUS_METHOD("Reply", "s", "", on_reply, SD_BUS_VTABLE_UNPRIVILEGED),
    SD_BUS_VTABLE_END};

static void cmd_script(const char *path) {
    sd_bus_error e = SD_BUS_ERROR_NULL;
    sd_bus_message *r = NULL;
    const char *unique = "";
    char tmp[] = "/tmp/qh-kwin-XXXXXX", name[64], obj[64], buf[4096];
    int id = -1, fd = mkstemp(tmp), k;
    if (fd < 0) { reply_err("no temporary file"); return; }
    FILE *in = fopen(path, "r"), *out = fdopen(fd, "w");
    sd_bus_get_unique_name(bus, &unique);
    fprintf(out, "const QH_DEST = \"%s\";\n", unique);
    size_t n;
    while (in && (n = fread(buf, 1, sizeof buf, in)) > 0) fwrite(buf, 1, n, out);
    if (in) fclose(in);
    fclose(out);
    snprintf(name, sizeof name, "qh-%d-%d", getpid(), ++n_script);
    free(reply_text);
    reply_text = NULL;
    k = sd_bus_call_method(bus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                           "loadScript", &e, &r, "ss", tmp, name);
    if (k >= 0) k = sd_bus_message_read(r, "i", &id);
    if (k >= 0 && id < 0) k = -EINVAL;
    if (k >= 0) {
        snprintf(obj, sizeof obj, "/Scripting/Script%d", id);
        k = sd_bus_call_method(bus, "org.kde.KWin", obj, "org.kde.kwin.Script",
                               "run", &e, NULL, "");
        while (k >= 0 && !reply_text && (k = sd_bus_process(bus, NULL)) > 0) {}
        /* No answer yet: KWin numbers a script by how many there are, so when
         * an older one has gone, the number is that of another one and ours
         * does not run. This starts all that do not. */
        if (!reply_text) {
            sd_bus_error_free(&e);
            k = sd_bus_call_method(bus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                                   "start", &e, NULL, "");
        }
    }
    double end = now_ms() + 3000;
    while (k >= 0 && !reply_text && now_ms() < end) {
        k = sd_bus_process(bus, NULL);
        if (k == 0) k = sd_bus_wait(bus, 100000);
    }
    if (reply_text) {
        printf("data %zu\n", strlen(reply_text));
        fputs(reply_text, stdout);
        fflush(stdout);
    } else
        reply_err(k < 0 ? (e.message ? e.message : strerror(-k)) : "the KWin script did not answer");
    sd_bus_call_method(bus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                       "unloadScript", NULL, NULL, "s", name);
    sd_bus_message_unref(r);
    sd_bus_error_free(&e);
    unlink(tmp);
}

int main(void) {
    char line[1024], path[1000];
    int x, y, w, h, t;
    int k = sd_bus_open_user(&bus);
    if (k >= 0) k = sd_bus_add_object_vtable(bus, NULL, "/qh", "qh.Reply", vtable, NULL);
    if (k < 0) { fprintf(stderr, "qh-kwin: no session bus (%s)\n", strerror(-k)); return 1; }
    while (fgets(line, sizeof line, stdin)) {
        while (sd_bus_process(bus, NULL) > 0) {}
        if (sscanf(line, "grab %d %d %d %d", &x, &y, &w, &h) == 4 && w > 0 && h > 0)
            cmd_grab(x, y, w, h);
        else if (sscanf(line, "wait %d %d %d %d %d", &x, &y, &w, &h, &t) == 5 && w > 0 && h > 0)
            cmd_wait(x, y, w, h, t);
        else if (sscanf(line, "pointer %d %d %d %d", &x, &y, &w, &h) == 4 && w > 0 && h > 0)
            cmd_pointer(x, y, w, h);
        else if (sscanf(line, "script %999[^\n]", path) == 1)
            cmd_script(path);
        else
            reply_err("usage: grab X Y W H | wait X Y W H TIMEOUT_MS | pointer X Y W H | script PATH");
    }
    return 0;
}
