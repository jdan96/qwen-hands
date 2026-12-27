"""Import this first: it keeps a speech test out of the way of whoever uses
the PC. At most 3 threads in all, on 3 cores and no others, at the lowest
priority. VOICE_THREADS=n is for one short look at how an engine scales."""
import os

THREADS = int(os.environ.get("VOICE_THREADS", 3))
# libraries that would otherwise take every core
for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
             "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[name] = str(THREADS)
os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")  # no waiting at full load
os.nice(19 - os.nice(0))


def cores():
    """One processor of each of the last THREADS cores."""
    seen = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        try:
            with open("/sys/devices/system/cpu/cpu%d/topology/core_id"
                      % cpu) as f:
                seen.setdefault(f.read().strip(), cpu)
        except OSError:
            seen.setdefault(cpu, cpu)
    return set(list(seen.values())[-THREADS:])


# whatever a library starts, it cannot use more than these
os.sched_setaffinity(0, cores())


def onnx_options():
    """For onnxruntime, which reads none of the variables above."""
    import onnxruntime
    o = onnxruntime.SessionOptions()
    o.intra_op_num_threads, o.inter_op_num_threads = THREADS, 1
    o.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return o
