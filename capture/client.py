"""Python side of qh-capture: one long-running helper process, reused per call.

    cap = Capture()
    w, h, rgb = cap.grab(0, 0, 576, 576)      # rgb: w*h*3 bytes
    changed = cap.wait(0, 0, 576, 576, 500)   # True if pixels in the rect changed

The helper is (re)started on demand, so a crash costs one restart, not the
caller. Errors reported by the helper raise CaptureError.
"""
import os
import select
import subprocess
import sys
import threading

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qh-capture")


class CaptureError(RuntimeError):
    pass


class Capture:
    def __init__(self, helper=HELPER, env=None):
        self.helper = helper
        self.env = env
        self._proc = None
        self._lock = threading.Lock()

    # -- process handling --
    def _start(self):
        if not os.access(self.helper, os.X_OK):
            raise CaptureError(f"{self.helper} missing: run capture/build.sh")
        self._proc = subprocess.Popen(
            [self.helper], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=self.env, close_fds=True,
            # its own session: Ctrl+C or a kill of the server's group must not
            # end qh-mac before it released a held button
            start_new_session=sys.platform == "darwin")

    def _alive(self):
        return self._proc is not None and self._proc.poll() is None

    def _kill(self):
        if self._proc is not None:
            try:
                self._proc.kill()
                self._proc.wait(timeout=2)
            except Exception:
                pass
            for f in (self._proc.stdin, self._proc.stdout):
                try:
                    f.close()
                except Exception:
                    pass
        self._proc = None

    def close(self):
        with self._lock:
            if self._alive():
                try:
                    self._proc.stdin.close()
                    self._proc.wait(timeout=2)
                except Exception:
                    pass
            self._kill()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self._kill()
        except Exception:
            pass

    # -- protocol --
    def _request(self, line, read_reply, deadline=5.0, retry=True):
        """Send one command line and parse the reply with read_reply(stdout).
        If the helper is dead or dies mid-reply, restart it and retry once
        (retry=False: never, for a command that must not happen twice)."""
        with self._lock:
            for attempt in (0, 1) if retry else (1,):
                if not self._alive():
                    self._kill()
                    self._start()
                try:
                    self._proc.stdin.write(line.encode() + b"\n")
                    self._proc.stdin.flush()
                    # a sleeping or locked output never answers: give up
                    if not select.select([self._proc.stdout], [], [],
                                         deadline)[0]:
                        self._kill()
                        raise CaptureError("qh-capture did not answer in %g s"
                                           % deadline)
                    head = self._proc.stdout.readline()
                    if not head:
                        raise EOFError
                    head = head.decode(errors="replace").rstrip("\n")
                    if head.startswith("err "):
                        raise CaptureError(head[4:])
                    return read_reply(head, self._proc.stdout)
                except (BrokenPipeError, EOFError):
                    code = self._proc.poll() if self._proc else None
                    self._kill()
                    if attempt:
                        raise CaptureError(f"qh-capture died (exit code {code})")

    def grab(self, x, y, w, h, side=None):
        """Capture a rect of the output. Returns (w, h, rgb_bytes); w/h can be
        smaller than asked when the rect sticks out of the output.
        side (qh-mac only): every pixel of a Retina display, scaled down to
        this longest side, instead of one pixel per point."""
        def read(head, out):
            parts = head.split()
            if len(parts) != 3 or parts[0] != "ok":
                raise CaptureError(f"bad reply: {head!r}")
            rw, rh = int(parts[1]), int(parts[2])
            data = out.read(rw * rh * 3)
            if len(data) != rw * rh * 3:
                raise EOFError
            return rw, rh, data
        return self._request(f"grab {int(x)} {int(y)} {int(w)} {int(h)}" +
                             (f" {int(side)}" if side else ""), read)

    def wait(self, x, y, w, h, timeout_ms):
        """Block until pixels inside the rect differ from how they were when
        the call started (True), or until timeout_ms passes (False)."""
        def read(head, out):
            if head == "changed":
                return True
            if head == "timeout":
                return False
            raise CaptureError(f"bad reply: {head!r}")
        return self._request(
            f"wait {int(x)} {int(y)} {int(w)} {int(h)} {max(0, int(timeout_ms))}", read,
            deadline=max(0, timeout_ms) / 1000.0 + 5.0)

    def where(self, w, h):
        """qh-capture only: (x, y) of the pointer on the output, which is
        w x h; None when it is hidden or on another one."""
        def read(head, out):
            if head == "none":
                return None
            parts = head.split()
            if len(parts) != 3 or parts[0] != "at":
                raise CaptureError(f"bad reply: {head!r}")
            return float(parts[1]), float(parts[2])
        return self._request(f"where {int(w)} {int(h)}", read)

    def pointer_shown(self, x, y, w, h):
        """qh-kwin only: is the pointer drawn inside this rectangle?"""
        def read(head, out):
            if head not in ("shown", "hidden"):
                raise CaptureError(f"bad reply: {head!r}")
            return head == "shown"
        return self._request(f"pointer {int(x)} {int(y)} {int(w)} {int(h)}", read)

    def script(self, path):
        """qh-kwin only: run a KWin script file; the text it sends back."""
        return self.data(f"script {path}")

    def do(self, line, retry=False):
        """qh-mac only: a command that answers "ok". It is sent once; with
        retry (letting go of a key) again when the helper dies or hangs."""
        def read(head, out):
            if head != "ok":
                raise CaptureError(f"bad reply: {head!r}")
        try:
            return self._request(line, read, retry=retry)
        except CaptureError:
            if not retry:
                raise
            return self._request(line, read)

    def data(self, line):
        """A command that answers "data N" and N bytes of text."""
        def read(head, out):
            parts = head.split()
            if len(parts) != 2 or parts[0] != "data":
                raise CaptureError(f"bad reply: {head!r}")
            data = out.read(int(parts[1]))
            if len(data) != int(parts[1]):
                raise EOFError
            return data.decode("utf-8", errors="replace")
        return self._request(line, read)
