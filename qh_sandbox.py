"""qh_sandbox: run model-written Python in a bubblewrap box (for a run_code tool).

The program runs as its own process inside `bwrap`:
  - no network, no /dev/input, no Wayland socket, no home folder;
  - /usr read-only, a private /tmp, and one writable work folder;
  - its only way out is a socket back to this process, where every call
    goes through `handler(name, args)` (the qwen-hands tool functions).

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
import subprocess
import sys
import time

OUTPUT_LIMIT = 4000          # characters of print() output returned
DEFAULT_TIMEOUT_S = 60.0     # wall clock for one run
DEFAULT_MAX_CALLS = 1000000  # api calls per run (the time limit and the stop key are the real limits)
MEMORY_LIMIT = 1 << 30       # 1 GiB address space
FILE_LIMIT = 16 << 20        # 16 MiB per written file

# Runs inside the box: connects `api` to the socket, then runs the program.
BOOTSTRAP = r'''
import base64, io, json, os, socket, sys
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

api = _Api(%(names)r)
if os.path.isdir("/skills"):
    sys.path.insert(0, "/skills")  # saved skills import each other
_code = sys.stdin.read()
_globals = {"__name__": "__main__", "api": api, "SandboxError": SandboxError}
exec(compile(_code, "<run_code>", "exec"), _globals)
'''


def available():
    """True when bubblewrap is installed."""
    return shutil.which("bwrap") is not None


def bwrap_argv(workdir, python="/usr/bin/python3", skills=None):
    """The bwrap command line for one run, with `workdir` writable as /work
    and the `skills` folder, when given, read-only as /skills."""
    argv = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session",
            "--clearenv", "--ro-bind", "/usr", "/usr"]
    for name in ("lib", "lib64", "bin", "sbin"):  # merged-/usr systems
        if os.path.islink("/" + name):
            argv += ["--symlink", os.readlink("/" + name), "/" + name]
        elif os.path.isdir("/" + name):
            argv += ["--ro-bind", "/" + name, "/" + name]
    argv += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
             "--bind", workdir, "/work", "--chdir", "/work",
             ] + (["--ro-bind", skills, "/skills"]
                  if skills and os.path.isdir(skills) else []) + [
             "--setenv", "HOME", "/work", "--setenv", "PATH", "/usr/bin",
             "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
             "--setenv", "PYTHONIOENCODING", "utf-8",
             python, "-I", "-c"]
    return argv


def _limits(cpu_s):
    def apply():
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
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
        max_calls=DEFAULT_MAX_CALLS, stopped=lambda: False, skills=None):
    """Run `code` in the box. `handler(name, args)` serves each api call and
    returns something JSON-serializable (or raises to report an error).
    `names` lists the api functions the program may call. `stopped()` is
    checked before every call and while waiting; True ends the run at once.

    Returns {"ok", "output", "calls", "seconds", "reason"} where reason is
    "done", "error", "timeout", "stopped", "budget" or "unavailable".
    """
    started = time.monotonic()
    result = {"ok": False, "output": "", "calls": 0, "seconds": 0.0,
              "reason": "unavailable"}
    if not available():
        result["output"] = "run_code needs bubblewrap (bwrap), which is not installed."
        return result
    os.makedirs(workdir, exist_ok=True)
    names = sorted(set(names))
    parent, child = socket.socketpair()
    # the child's end keeps its number through bwrap (pass_fds)
    boot = BOOTSTRAP % {"fd": child.fileno(), "names": names}
    argv = bwrap_argv(os.path.abspath(workdir),
                      skills=os.path.abspath(skills) if skills else None) + [boot]

    proc = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, pass_fds=(child.fileno(),),
        preexec_fn=_limits(int(timeout_s) + 5), start_new_session=True)
    child.close()
    proc.stdin.write(code.encode("utf-8"))
    proc.stdin.close()

    out = bytearray()
    buf = b""
    reason = None
    calls = 0
    poller = select.poll()
    poller.register(parent, select.POLLIN)
    poller.register(proc.stdout, select.POLLIN)
    socket_open = stdout_open = True
    try:
        while socket_open or stdout_open:
            if stopped():
                reason = "stopped"
                break
            left = timeout_s - (time.monotonic() - started)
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
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if stopped():
                        reason = "stopped"
                        break
                    calls += 1
                    if calls > max_calls:
                        reason = "budget"
                        break
                    reply = _serve(line, handler, names)
                    parent.sendall((json.dumps(reply) + "\n").encode("utf-8"))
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
             "stopped": "stopped: the user took over.",
             "budget": "stopped: more than %d api calls." % max_calls}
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
