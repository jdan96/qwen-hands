"""qh_sandbox: run model-written Python in a bubblewrap box (for a run_code tool).

The program runs as its own process inside `bwrap`:
  - no network, no /dev/input, no Wayland socket, no home folder;
  - /usr read-only, a private /tmp, and one writable work folder;
  - its only way out is a socket back to this process, where every call
    goes through `handler(name, args)` (the qwen-hands tool functions).

On a Mac the box is Apple's sandbox-exec with a deny-everything profile
(MAC_PROFILE). It gives the same: no network or other sockets, no system
services (so no window server, input, clipboard or keychain), no devices, and
files only from macOS itself, Python and the work folder. It cannot hide the
rest behind other paths or give the program its own process list, so there
the program may not start processes at all, and the work folder keeps its
real name instead of /work.

The server keeps control: it checks the stop flag before every call, counts
calls, enforces a wall-clock timeout and kills the whole box (process group
and PID namespace) when any limit is hit. Nothing here imports qwen_hands.

Inside the box the program sees an `api` object. Each allowed name becomes a
function, `api.click(points=[[10, 20]])`, returning what the handler returned.
`api.grab(...)` results that carry "png_b64" or "jpeg_b64" are turned into
Pillow images when Pillow is available. print() output is what the model gets
back (cut to OUTPUT_LIMIT characters).
"""

import json
import os
import resource
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

OUTPUT_LIMIT = 4000          # characters of print() output returned
DEFAULT_TIMEOUT_S = 60.0     # wall clock for one run
DEFAULT_MAX_CALLS = 1000000  # api calls per run (the time limit and the stop key are the real limits)
MEMORY_LIMIT = 1 << 30       # 1 GiB address space
FILE_LIMIT = 16 << 20        # 16 MiB per written file
REQUEST_LIMIT = 4 << 20      # 4 MiB for one api call's arguments

# Runs inside the box: connects `api` to the socket, then runs the program.
BOOTSTRAP = r'''
import base64, io, json, os, socket, sys
if %(limits)r:  # hard limits: the program cannot raise them again
    import resource
    for _what, _most in %(limits)r:
        resource.setrlimit(getattr(resource, _what), (_most, _most))
    del resource, _what, _most
_sock = socket.socket(fileno=%(fd)d)
_rfile = _sock.makefile("r", encoding="utf-8")
_next_id = [0]

class SandboxError(Exception):
    pass

def _call(name, args):
    _next_id[0] += 1
    _sock.sendall((json.dumps({"id": _next_id[0], "fn": name, "args": args}) + "\n").encode())
    line = _rfile.readline()
    if not line:
        raise SystemExit("the server closed the connection (stopped or out of budget)")
    reply = json.loads(line)
    if not reply.get("ok"):
        raise SandboxError(reply.get("error", "call failed"))
    return _decode(reply.get("result"))

def _decode(result):
    if isinstance(result, dict) and "image_path" in result:
        if result["image_path"].startswith("/work/"):  # a Mac's real folder
            result["image_path"] = %(work)r + result["image_path"][5:]
        try:
            from PIL import Image
        except ImportError:
            return result
        img = Image.open(result["image_path"])
        img.load()  # lossless: the exact screen pixels
        out = dict(result)
        del out["image_path"]
        out["image"] = img
        return out
    if isinstance(result, dict):
        for key in ("png_b64", "jpeg_b64"):
            if key in result:
                try:
                    from PIL import Image
                    img = Image.open(io.BytesIO(base64.b64decode(result[key])))
                    img.load()
                    out = dict(result)
                    del out[key]
                    out["image"] = img
                    return out
                except ImportError:
                    return result
    return result

class _Api:
    def __init__(self, names):
        for name in names:
            setattr(self, name, self._make(name))
    @staticmethod
    def _make(name):
        def fn(**kwargs):
            return _call(name, kwargs)
        fn.__name__ = name
        return fn

_loads = json.loads  # windows() used to be text: json.loads(api.windows())
json.loads = lambda s, *a, **k: s if isinstance(s, list) else _loads(s, *a, **k)

api = _Api(%(names)r)
sys.path += %(packages)r
if os.path.isdir(%(skills)r):  # saved skills import each other; last, so
    sys.path.append(%(skills)r)  # none can take the place of a real module
import builtins
builtins.api, builtins.SandboxError = api, SandboxError  # for those skills
if sys.platform == "darwin":
    try:
        open("/etc/hosts").close()
    except OSError:
        pass
    else:
        raise SystemExit("the sandbox is not working: nothing was run")
_code = sys.stdin.read()
_globals = {"__name__": "__main__", "api": api, "SandboxError": SandboxError}
exec(compile(_code, "<run_code>", "exec"), _globals)
'''


MAC = sys.platform == "darwin"
SANDBOX_EXEC = "/usr/bin/sandbox-exec"

# Everything not named here is refused: network, mach services, IOKit, shared
# memory, fork, signals to others. "deny default" alone still lets a program
# read other processes' arguments and environment: the second line stops that.
MAC_PROFILE = """(version 1)
(deny default)
(deny file-map-executable iokit-get-properties process-info* nvram*
  dynamic-code-generation)
(allow process-exec (literal %(python)s))
(allow signal (target self))
(allow process-info* (target self))
(allow sysctl-read (sysctl-name "hw.ncpu") (sysctl-name "hw.logicalcpu")
  (sysctl-name "hw.pagesize") (sysctl-name "hw.pagesize_compat")
  (sysctl-name "hw.memsize") (sysctl-name "hw.optional.arm64")
  (sysctl-name-prefix "hw.optional.") (sysctl-name "hw.cachelinesize")
  (sysctl-name "hw.cputype") (sysctl-name "hw.cpufamily")
  (sysctl-name "kern.osversion") (sysctl-name "kern.osrelease")
  (sysctl-name "kern.osproductversion") (sysctl-name "kern.ostype")
  (sysctl-name "kern.version") (sysctl-name "hw.machine")
  (sysctl-name "kern.hostname"))
(allow file-read* (literal "/") (literal "/dev/null") (literal "/dev/zero")
  (literal "/dev/random") (literal "/dev/urandom"))
(allow file-write-data (literal "/dev/null"))
(allow file-read* file-map-executable %(system)s)
(allow file-read-metadata %(parents)s)
(allow file-read* (subpath %(skills)s))
(allow file-read* file-write* (subpath %(work)s))
"""


def available():
    """True when the sandbox tool (bubblewrap, sandbox-exec) is there."""
    if MAC:
        return os.access(SANDBOX_EXEC, os.X_OK)
    return shutil.which("bwrap") is not None


def mac_packages():
    """The folders Pillow and numpy are in, for a Python in a venv."""
    import importlib.util
    found = []
    for name in ("PIL", "numpy"):
        spec = importlib.util.find_spec(name)
        if spec and spec.origin:
            found.append(os.path.dirname(os.path.dirname(
                os.path.realpath(spec.origin))))
    return sorted(set(found))


def mac_argv(workdir, skills=None):
    """The sandbox-exec command line for one run."""
    prefix = os.path.realpath(sys.base_prefix)
    # a framework Python starts itself again as this program: name it directly
    python = os.path.join(prefix, "Resources/Python.app/Contents/MacOS/Python")
    if not os.path.exists(python):
        python = os.path.realpath(getattr(sys, "_base_executable", None)
                                  or sys.executable)
    system = ["/usr/lib", "/usr/share", "/System/Library",
              "/System/Volumes/Preboot/Cryptexes", prefix]
    for brew in ("/opt/homebrew", "/usr/local"):
        if prefix.startswith(brew + "/"):  # Python's own libraries; not etc, var
            system += [brew + "/Cellar", brew + "/opt"]
    packages = mac_packages()
    system += packages
    parents = set()  # Python looks at each folder on the way, not inside them
    for path in system + [workdir, python] + ([skills] if skills else []):
        while path != "/":
            path = os.path.dirname(path)
            parents.add(path)
    def q(path):  # quoted like JSON's strings, but it has no \\u
        return json.dumps(path, ensure_ascii=False)
    profile = MAC_PROFILE % {
        "python": q(python), "work": q(workdir),
        "skills": q(skills or workdir),
        "system": " ".join("(subpath %s)" % q(p) for p in system),
        "parents": " ".join("(literal %s)" % q(p) for p in sorted(parents))}
    return [SANDBOX_EXEC, "-p", profile, python, "-I", "-c"]


def _mac_memory_guard(proc, killed):
    """macOS ignores RLIMIT_AS: look 50 times a second, kill over the limit."""
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    info = (ctypes.c_uint64 * 64)()  # rusage_info_v0: uuid, 7 numbers, footprint
    while proc.poll() is None:
        if lib.proc_pid_rusage(proc.pid, 0, ctypes.byref(info)) == 0 and \
                info[9] > MEMORY_LIMIT:
            killed.append(True)
            _kill(proc)
            return
        time.sleep(0.02)


def bwrap_argv(workdir, python="/usr/bin/python3", skills=None):
    """The bwrap command line for one run, with `workdir` writable as /work
    and the `skills` folder, when given, read-only as /skills."""
    argv = ["bwrap", "--unshare-all", "--hostname", "box", "--die-with-parent", "--new-session",
            "--clearenv", "--ro-bind", "/usr", "/usr"]
    for name in ("lib", "lib64", "bin", "sbin"):  # merged-/usr systems
        if os.path.islink("/" + name):
            argv += ["--symlink", os.readlink("/" + name), "/" + name]
        elif os.path.isdir("/" + name):
            argv += ["--ro-bind", "/" + name, "/" + name]
    argv += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
             "--bind", workdir, "/work", "--chdir", "/work",
             ] + (["--ro-bind", skills, "/skills"]
                  if skills and os.path.isdir(skills) else [])
    if os.path.exists("/proc/keys"):  # the names of the user's: see KEY_CALLS
        argv += ["--ro-bind", "/dev/null", "/proc/keys"]
    argv += ["--setenv", "HOME", "/work", "--setenv", "PATH", "/usr/bin",
             "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
             "--setenv", "PYTHONIOENCODING", "utf-8",
             python, "-I", "-c"]
    return argv


# The kernel's key store (add_key, request_key, keyctl: three numbers in a row)
# is not one of the things a box has of its own: the program would have the
# session keyring of the user. {machine: (architecture, first number), ...}
KEY_CALLS = {"x86_64": ((0xC000003E, 248), (0x40000003, 286)),
             "aarch64": ((0xC00000B7, 217), (0x40000028, 309))}


def _no_keys():
    """The seccomp filter that refuses those calls, for bwrap; b"" on other
    machines."""
    steps = []
    for arch, first in KEY_CALLS.get(os.uname().machine, ()):
        steps += [(0x20, 0, 0, 4), (0x15, 0, 6, arch),  # else the next one
                  (0x20, 0, 0, 0), (0x54, 0, 0, 0xBFFFFFFF),  # x32: one more bit
                  (0x35, 0, 2, first), (0x25, 1, 0, first + 2),
                  (0x06, 0, 0, 0x50001),  # "operation not permitted"
                  (0x06, 0, 0, 0x7FFF0000)]  # all others are allowed
    steps += steps[-1:]
    return b"".join(struct.pack("=HBBI", *step) for step in steps)


def _limits(cpu_s):
    """Linux: for the bootstrap, which sets them before the program starts.
    PROCESSES counts inside the box only (it has its own user namespace)."""
    return [("RLIMIT_AS", MEMORY_LIMIT), ("RLIMIT_FSIZE", FILE_LIMIT),
            ("RLIMIT_CPU", cpu_s), ("RLIMIT_CORE", 0),
            ("RLIMIT_NPROC", PROCESSES)]


PROCESSES = 256  # numpy starts a thread per core


def _mac_limits(cpu_s):
    def apply():
        signal.alarm(cpu_s)  # also ends it when this server was killed
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_LIMIT, FILE_LIMIT))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def _kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run(code, handler, names, workdir, timeout_s=DEFAULT_TIMEOUT_S,
        max_calls=DEFAULT_MAX_CALLS, stopped=lambda: False, skills=None,
        waited=lambda: 0.0):
    """Run `code` in the box. `handler(name, args)` serves each api call and
    returns something JSON-serializable (or raises to report an error).
    `names` lists the api functions the program may call. `stopped()` is
    checked before every call and while waiting; True ends the run at once,
    and so does a text, which says why when it was not the user. waited():
    seconds so far that do not count, because the user had the mouse.

    Returns {"ok", "output", "calls", "seconds", "reason"} where reason is
    "done", "error", "timeout", "stopped", "budget" or "unavailable".
    """
    started = time.monotonic()
    result = {"ok": False, "output": "", "calls": 0, "seconds": 0.0,
              "reason": "unavailable"}
    if not available():
        result["output"] = "run_code needs %s, which is not installed." % (
            SANDBOX_EXEC if MAC else "bubblewrap (bwrap)")
        return result
    os.makedirs(workdir, exist_ok=True)
    names = sorted(set(names))
    parent, child = socket.socketpair()
    # the child's end keeps its number through bwrap (pass_fds)
    fields = {"fd": child.fileno(), "names": names, "work": "/work",
              "skills": "/skills", "packages": [],
              "limits": [] if MAC else _limits(int(timeout_s) + 5)}
    extra, fds = {}, [child.fileno()]
    if MAC:
        workdir = os.path.realpath(workdir)
        skills = os.path.realpath(skills) if skills else None
        fields.update(work=workdir, skills=skills or "/nonexistent",
                      packages=mac_packages())
        argv = mac_argv(workdir, skills)
        extra = {"cwd": workdir, "env": {
            "HOME": workdir, "TMPDIR": workdir, "PATH": "/usr/bin",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"},
            "preexec_fn": _mac_limits(int(timeout_s) + 5)}
    else:
        argv = bwrap_argv(os.path.abspath(workdir),
                          skills=os.path.abspath(skills) if skills else None)
        # bwrap stays in the box as process 1, where the program can read the
        # environment it was started with: keys and tokens, if it had ours
        argv[0] = shutil.which("bwrap") or argv[0]  # not found without PATH
        extra = {"env": {}}
        rules = _no_keys()
        if rules:
            rules_fd, end = os.pipe()
            os.write(end, rules)
            os.close(end)
            fds.append(rules_fd)
            argv[1:1] = ["--seccomp", str(rules_fd)]
    argv.append(BOOTSTRAP % fields)

    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, pass_fds=fds,
            start_new_session=True, **extra)
    finally:
        for fd in fds[1:]:
            os.close(fd)
    child.close()
    parent.settimeout(5)  # a program that never reads its answers ends
    too_big = []
    if MAC:
        threading.Thread(target=_mac_memory_guard, args=(proc, too_big),
                         daemon=True).start()
    proc.stdin.write(code.encode("utf-8"))
    proc.stdin.close()

    out = bytearray()
    buf = b""
    reason = why = None
    calls = 0
    poller = select.poll()
    poller.register(parent, select.POLLIN)
    poller.register(proc.stdout, select.POLLIN)
    socket_open = stdout_open = True
    try:
        while socket_open or stdout_open:
            why = stopped()
            if why:
                reason = "stopped"
                break
            left = timeout_s + waited() - (time.monotonic() - started)
            if left <= 0:
                reason = "timeout"
                break
            for fd, _ in poller.poll(min(left, 0.05) * 1000):
                if fd == proc.stdout.fileno():
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        poller.unregister(fd)
                        stdout_open = False
                    else:
                        out += chunk
                        if len(out) > OUTPUT_LIMIT * 8:  # keep head and tail
                            out = out[:OUTPUT_LIMIT * 2] + \
                                b"\n\x00CUT\x00\n" + out[-OUTPUT_LIMIT * 2:]
                    continue
                chunk = parent.recv(65536)
                if not chunk:
                    poller.unregister(parent)
                    socket_open = False
                    continue
                buf += chunk
                if len(buf) > REQUEST_LIMIT and b"\n" not in buf:
                    reason = "too much"
                    break
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    why = stopped()
                    if why:
                        reason = "stopped"
                        break
                    calls += 1
                    if calls > max_calls:
                        reason = "budget"
                        break
                    reply = _serve(line, handler, names)
                    try:
                        parent.sendall((json.dumps(reply) + "\n").encode("utf-8"))
                    except (TimeoutError, socket.timeout):  # two until 3.10
                        reason = "not reading"
                        break
                    except (BrokenPipeError, ConnectionResetError):
                        break  # it ended without waiting for the answer
                if reason:
                    break
            if reason:
                break
    finally:
        if reason:
            _kill(proc)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            _kill(proc)
            proc.wait()
        parent.close()
        proc.stdout.close()

    text = out.decode("utf-8", errors="replace")
    if "\x00CUT\x00" in text or len(text) > OUTPUT_LIMIT:
        head, _, tail = text.partition("\n\x00CUT\x00\n")
        tail = tail or head
        text = (head[:OUTPUT_LIMIT // 2] +
                "\n[... output cut: the first and last %d characters ...]\n"
                % (OUTPUT_LIMIT // 2) + tail[-OUTPUT_LIMIT // 2:])
    if not reason:
        reason = "done" if proc.returncode == 0 else "error"
    notes = {"timeout": "stopped: the program ran longer than %gs." % timeout_s,
             "stopped": "stopped: %s." % (
                 why if isinstance(why, str) else "the user took over"),
             "budget": "stopped: more than %d api calls." % max_calls,
             "too much": "stopped: one api call was larger than %d MiB."
                         % (REQUEST_LIMIT >> 20),
             "not reading": "stopped: the program did not read an answer."}
    if too_big:
        reason = "error"
        notes["error"] = "stopped: more than %d MiB of memory." % (MEMORY_LIMIT >> 20)
    if reason in notes:
        text = (text + "\n" if text else "") + notes[reason]
    result.update(ok=(reason == "done"), output=text, calls=min(calls, max_calls),
                  seconds=round(time.monotonic() - started, 3), reason=reason)
    return result


def _serve(line, handler, names):
    try:
        msg = json.loads(line)
        rid, name, args = msg.get("id"), msg.get("fn"), msg.get("args") or {}
    except (ValueError, AttributeError):
        return {"id": None, "ok": False, "error": "bad request"}
    if name not in names:
        return {"id": rid, "ok": False, "error": "unknown api function %r" % name}
    if not isinstance(args, dict):
        return {"id": rid, "ok": False, "error": "arguments must be keywords"}
    try:
        return {"id": rid, "ok": True, "result": handler(name, args)}
    except Exception as e:  # the program sees it as SandboxError
        return {"id": rid, "ok": False, "error": "%s: %s" % (type(e).__name__, e)}


if __name__ == "__main__":  # quick manual check: python3 qh_sandbox.py
    demo = run("print('sum', api.add(a=2, b=3))",
               lambda n, a: a["a"] + a["b"], ["add"], "/tmp/qh-sandbox-demo")
    print(demo)
    sys.exit(0 if demo["ok"] else 1)
