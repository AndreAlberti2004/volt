# ===========================================================================
# MODULE 50_stress.py
# ===========================================================================
# ---------------------------------------------------------------------------
# 50_stress.py  |  Stress tests: CPU (spawn workers, numpy BLAS matmul with exact verification), RAM (pattern write and
# verify on preallocated buffers), GPU (WebGL2 page in its own Edge window, exact checks on offscreen framebuffers),
# telemetry (sensors_* from 20_sensors, nvidia-smi limits) and honest verdicts.
#
# Rules this module follows (from the v2 review R4 + S3 + S8):
#   * stability pass/fail comes ONLY from verified checks (matmul compare, RAM pattern compare, GPU integer/float FBO
#     checks). A short run says "quick check", never "stable".
#   * a CPU clock step after ~40-50 s is the Intel turbo window ending (PL2 -> PL1), reported as INFO unless a real
#     temperature source says otherwise.
#   * "GPU held at base power" needs reason bit 0x4 at ~the default limit with a load that saturates the GPU; the load
#     reached (W) is always shown so a light test is never read as a pass on power.
#   * GPU mismatches seen while the page was hidden or not in front make the run INVALID instead of counting errors.
#   * the msedge.exe GPU preference fallback is TEMPORARY: journaled before the write, restored at the end (also on
#     cancel, at exit, and at the next start after a crash).
# Worker processes use the "spawn" start method: the targets are module-level functions, the module top level is cheap
# and side-effect free, and the app entry point (90_cli) runs only under `if __name__ == "__main__"`.
# ---------------------------------------------------------------------------

STRESS_KINDS = ("cpu", "ram", "gpu", "combo", "full")
STRESS_HISTORY_MAX = 25
STRESS_MAX_SAMPLES = 1200
STRESS_LONG_S = 900                 # below this a clean run is a "quick check"
STRESS_GPU_MAX_LEVEL = 16
STRESS_GPU_WARM_S = 15              # page warm-up + load ramp excluded from GPU power stats
STRESS_THREAD_ENV = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS",
                     "VECLIB_MAXIMUM_THREADS")
STRESS_REASON_BITS = (
    (0x1, "gpu_idle"), (0x2, "app_clocks"), (0x4, "sw_power_cap"), (0x8, "hw_slowdown"), (0x10, "sync_boost"),
    (0x20, "sw_thermal"), (0x40, "hw_thermal"), (0x80, "hw_power_brake"), (0x100, "display_clock"),
    (0x200, "board_limit"), (0x400, "reliability"),
)
_STRESS_REASON_ALIASES = {
    "gpuidle": 0x1, "idle": 0x1, "applicationsclockssetting": 0x2, "appclocks": 0x2, "applicationclocks": 0x2,
    "swpowercap": 0x4, "powercap": 0x4, "swpower": 0x4, "hwslowdown": 0x8, "syncboost": 0x10,
    "swthermalslowdown": 0x20, "swthermal": 0x20, "hwthermalslowdown": 0x40, "hwthermal": 0x40,
    "hwpowerbrakeslowdown": 0x80, "hwpowerbrake": 0x80, "powerbrake": 0x80, "displayclocksetting": 0x100,
    "displayclock": 0x100, "boardlimit": 0x200, "reliability": 0x400,
}

_STRESS_LOCK = threading.RLock()
_STRESS_ENV_LOCK = threading.Lock()
_STRESS_LIVE = {"job": None, "kind": None, "t": None, "seconds": None, "sample": None, "started": None}
_STRESS_GPU = {}                    # run id -> state shared with the /api/stress/gpu/report handler
_STRESS_GPU_STANDALONE = {"last": None}
_STRESS_POOLS = []                  # live StressPool objects (atexit kills them)
_STRESS_JOBOBJ = [None]             # Windows Job Object handle (KILL_ON_JOB_CLOSE) for worker processes
_STRESS_WARNED = set()


def _stress_warn_once(key, msg):
    if key not in _STRESS_WARNED:
        _STRESS_WARNED.add(key)
        log(msg, level="warn")


def _stress_is_admin():
    try:
        return bool(ADMIN)
    except NameError:
        return False


# ---------------------------------------------------------------------------
# Worker side (runs inside spawned child processes). Keep these module-level and self-contained.
# ---------------------------------------------------------------------------

def _stress_worker_setup(low_priority):
    """Per-worker process setup: one BLAS thread, optional BELOW_NORMAL priority, and the Windows HighQoS tag
    (ProcessPowerThrottling opt-out) so EcoQoS / window-occlusion heuristics cannot park the worker on slow cores."""
    for k in STRESS_THREAD_ENV:
        os.environ[k] = "1"
    if IS_WIN:
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            hproc = ctypes.c_void_p(k32.GetCurrentProcess())
            if low_priority:
                k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
                k32.SetPriorityClass(hproc, 0x00004000)            # BELOW_NORMAL_PRIORITY_CLASS
            # PROCESS_POWER_THROTTLING_STATE {Version=1, ControlMask=EXECUTION_SPEED, StateMask=0} -> HighQoS
            state = (ctypes.c_uint32 * 3)(1, 0x1, 0x0)
            k32.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
            k32.SetProcessInformation(hproc, 4, ctypes.byref(state), ctypes.sizeof(state))   # ProcessPowerThrottling
        except Exception:
            pass
    elif low_priority:
        try:
            os.nice(10)
        except Exception:
            pass


def _stress_parent_watch():
    """Callable returning False once the parent (VOLT backend) is gone, so orphans stop by themselves."""
    try:
        import multiprocessing as _mp
        pp = _mp.parent_process()
    except Exception:
        pp = None
    if pp is None:
        return lambda: True
    return pp.is_alive


def _stress_py_block(buf):
    """Fallback CPU unit without numpy: blake2b + zlib round trip (C code) plus an integer/float Python loop.
    Deterministic, so the result is compared exactly with the reference. Much lighter than BLAS matmul."""
    import zlib
    digest = hashlib.blake2b(buf, digest_size=32).hexdigest()
    packed = zlib.compress(buf, 6)
    same = zlib.decompress(packed) == buf
    x, acc = 0.0, 0
    for i in range(1, 2001):
        x = x * 0.9990001 + math.sqrt(i) * math.sin(i * 0.001)
        acc = (acc * 1103515245 + i) & 0xFFFFFFFF
    return digest, len(packed), same, x, acc


def _stress_cpu_worker(wid, stop_evt, q, seconds, use_numpy, low_priority):
    """CPU worker. Messages: ("ready", wid, mode, exact) once, ("cpu", wid, flops, errors, checks) every ~0.5 s,
    ("err", wid, text) on a crash, ("end", wid) at the end."""
    _stress_worker_setup(low_priority)
    alive = _stress_parent_watch()
    end = time.perf_counter() + seconds
    work, errors, checks = 0.0, 0, 0
    try:
        npm = None
        if use_numpy:
            try:
                import numpy as npm
            except Exception:
                npm = None
        last = last_alive = time.perf_counter()
        if npm is not None:
            n = 384
            rng = npm.random.RandomState(1234 + wid)
            a = rng.standard_normal((n, n))
            b = rng.standard_normal((n, n))
            ref = npm.matmul(a, b)
            c = npm.empty_like(ref)
            reps = []
            for _ in range(3):
                npm.matmul(a, b, out=c)
                reps.append(float(npm.max(npm.abs(c - ref))))
            exact = max(reps) == 0.0                     # MKL/OpenBLAS single thread is bit-reproducible here
            tol = 0.0 if exact else max(1e-12, max(reps) * 8.0)
            per = 2.0 * n ** 3
            q.put(("ready", wid, "numpy", exact))
            while not stop_evt.is_set():
                now = time.perf_counter()
                if now >= end:
                    break
                npm.matmul(a, b, out=c)
                ok = bool(npm.array_equal(c, ref)) if exact else float(npm.max(npm.abs(c - ref))) <= tol
                checks += 1
                if not ok:
                    errors += 1
                work += per
                if now - last >= 0.5:
                    q.put(("cpu", wid, work, errors, checks))
                    work, errors, checks, last = 0.0, 0, 0, now
                    if now - last_alive >= 1.0:
                        last_alive = now
                        if not alive():
                            break
        else:
            seed = b"".join(hashlib.sha256(("volt-%d-%d" % (wid, i)).encode("ascii")).digest() for i in range(4096))
            buf = seed * 2                                # 256 KB, half compressible
            ref = _stress_py_block(buf)
            per = 1.0
            q.put(("ready", wid, "python", True))
            while not stop_evt.is_set():
                now = time.perf_counter()
                if now >= end:
                    break
                checks += 1
                if _stress_py_block(buf) != ref:
                    errors += 1
                work += per
                if now - last >= 0.5:
                    q.put(("cpu", wid, work, errors, checks))
                    work, errors, checks, last = 0.0, 0, 0, now
                    if now - last_alive >= 1.0:
                        last_alive = now
                        if not alive():
                            break
    except Exception as e:
        try:
            q.put(("err", wid, repr(e)[:300]))
        except Exception:
            pass
    try:
        q.put(("cpu", wid, work, errors, checks))
        q.put(("end", wid))
    except Exception:
        pass


def _stress_ram_worker(wid, stop_evt, q, mb, seconds, low_priority):
    """RAM worker: allocates its share ONCE, then loops patterns (address xor seed, constant 0xAA/0x55, walking ones,
    moving inversion) in random block order, verifying every 64-bit word without allocating inside the loop.
    Messages: ("ready", wid, "numpy"|"python", allocated_mb), ("ram", wid, bytes, errors, passes), ("err",..), ("end",..)."""
    _stress_worker_setup(low_priority)
    alive = _stress_parent_watch()
    end = time.perf_counter() + seconds
    done_bytes, errors, passes = 0, 0, 0
    rnd = random.Random(7919 * (wid + 1))
    try:
        npm = None
        try:
            import numpy as npm
        except Exception:
            npm = None
        total = max(16, int(mb)) * 1024 * 1024
        last = last_alive = time.perf_counter()
        if npm is not None:
            elems = 8 * 1024 * 1024 if total >= 256 * 1024 * 1024 else max(1 << 16, total // 8 // 4)
            blocks = []
            for _ in range(max(1, total // (elems * 8))):
                try:
                    blocks.append(npm.empty(elems, dtype=npm.uint64))
                except MemoryError:
                    break
            if not blocks:
                raise MemoryError("no RAM block could be allocated")
            base = npm.arange(elems, dtype=npm.uint64)
            npm.multiply(base, npm.uint64(0x9E3779B97F4A7C15), out=base)
            scratch = npm.empty_like(base)
            boolbuf = npm.empty(elems, dtype=bool)
            bbytes = elems * 8
            q.put(("ready", wid, "numpy", round(len(blocks) * bbytes / 1048576.0, 1)))
            k = 0
            while not stop_evt.is_set() and time.perf_counter() < end:
                k += 1
                mode = k % 4
                order = list(range(len(blocks)))
                rnd.shuffle(order)
                if mode == 1:
                    cval = npm.uint64(0xAAAAAAAAAAAAAAAA if (k // 4) % 2 else 0x5555555555555555)
                elif mode == 2:
                    cval = npm.uint64(1 << ((k // 4) % 64))
                else:
                    cval = None
                seeds = [npm.uint64(((k * 0x2545F4914F6CDD1D) ^ (wid << 48) ^ (bi * 0x9E3779B1)) & 0xFFFFFFFFFFFFFFFF)
                         for bi in range(len(blocks))]
                for bi in order:
                    if stop_evt.is_set():
                        break
                    if cval is None:
                        npm.bitwise_xor(base, seeds[bi], out=blocks[bi])
                    else:
                        blocks[bi].fill(cval)
                rnd.shuffle(order)
                for bi in order:
                    if stop_evt.is_set():
                        break
                    blk = blocks[bi]
                    if cval is None:
                        npm.bitwise_xor(base, seeds[bi], out=scratch)
                        npm.not_equal(blk, scratch, out=boolbuf)
                    else:
                        npm.not_equal(blk, cval, out=boolbuf)
                    bad = int(npm.count_nonzero(boolbuf))
                    done_bytes += 2 * bbytes
                    if mode == 3:                         # moving inversion: invert in place, verify the complement
                        npm.invert(blk, out=blk)
                        npm.invert(scratch, out=scratch)
                        npm.not_equal(blk, scratch, out=boolbuf)
                        bad += int(npm.count_nonzero(boolbuf))
                        done_bytes += 2 * bbytes
                    errors += bad
                    now = time.perf_counter()
                    if now - last >= 0.5:
                        q.put(("ram", wid, done_bytes, errors, passes))
                        done_bytes, errors, last = 0, 0, now
                        if now - last_alive >= 1.0:
                            last_alive = now
                            if not alive():
                                stop_evt.set()
                passes += 1
        else:
            size = 64 * 1024 * 1024 if total >= 256 * 1024 * 1024 else max(1 << 20, total // 4)
            size -= size % 256
            bufs = []
            for _ in range(max(1, total // size)):
                try:
                    bufs.append(bytearray(size))
                except MemoryError:
                    break
            if not bufs:
                raise MemoryError("no RAM block could be allocated")
            q.put(("ready", wid, "python", round(len(bufs) * size / 1048576.0, 1)))
            k = 0
            while not stop_evt.is_set() and time.perf_counter() < end:
                k += 1
                unit = bytes(((k * 37 + i * 11 + wid) ^ (0xFF if k % 2 else 0)) & 0xFF for i in range(256))
                pat = unit * (size // 256)
                order = list(range(len(bufs)))
                rnd.shuffle(order)
                for bi in order:
                    if stop_evt.is_set():
                        break
                    bufs[bi][:] = pat
                rnd.shuffle(order)
                for bi in order:
                    if stop_evt.is_set():
                        break
                    if bufs[bi] != pat:
                        mv, pv = memoryview(bufs[bi]), memoryview(pat)
                        for off in range(0, size, 65536):
                            if mv[off:off + 65536] != pv[off:off + 65536]:
                                errors += sum(1 for x, y in zip(mv[off:off + 65536], pv[off:off + 65536]) if x != y)
                    done_bytes += 2 * size
                    now = time.perf_counter()
                    if now - last >= 0.5:
                        q.put(("ram", wid, done_bytes, errors, passes))
                        done_bytes, errors, last = 0, 0, now
                        if now - last_alive >= 1.0:
                            last_alive = now
                            if not alive():
                                stop_evt.set()
                passes += 1
    except Exception as e:
        try:
            q.put(("err", wid, repr(e)[:300]))
        except Exception:
            pass
    try:
        q.put(("ram", wid, done_bytes, errors, passes))
        q.put(("end", wid))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Windows Job Object: workers die with the backend even on a hard kill
# ---------------------------------------------------------------------------

class _StressJobBasic(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32)]


class _StressJobExt(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _StressJobBasic), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _stress_jobobj():
    """Create (once) a Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. The handle lives as long as the backend."""
    if not IS_WIN:
        return None
    if _STRESS_JOBOBJ[0]:
        return _STRESS_JOBOBJ[0]
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        h = k32.CreateJobObjectW(None, None)
        if not h:
            return None
        info = _StressJobExt()
        info.BasicLimitInformation.LimitFlags = 0x00002000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):   # Extended limit info
            log("stress: SetInformationJobObject failed (%d)" % ctypes.get_last_error(), level="warn")
        _STRESS_JOBOBJ[0] = h
        return h
    except Exception:
        log_exc("stress: job object")
        return None


def _stress_jobobj_assign(pid):
    h = _stress_jobobj()
    if not h or not pid:
        return False
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        hp = k32.OpenProcess(0x0100 | 0x0001, False, int(pid))         # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not hp:
            return False
        try:
            return bool(k32.AssignProcessToJobObject(h, hp))
        finally:
            k32.CloseHandle(hp)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Worker pool (parent side)
# ---------------------------------------------------------------------------

class StressPool(object):
    """CPU/RAM worker processes (spawn). start() -> poll() each tick -> stop() (always, in a finally)."""

    def __init__(self, low_priority=True):
        self.low_priority = bool(low_priority)
        self.procs = []
        self.q = None
        self.stop_evt = None
        self.threads_mode = False
        self.notes = []
        self.ready = {}
        self.errors = []
        self.ended = set()
        self._backlog = []

    def _spawn(self, cpu_workers, ram_workers, ram_mb, seconds, use_numpy):
        import multiprocessing as _mp
        ctx = _mp.get_context("spawn")
        self.stop_evt = ctx.Event()
        self.q = ctx.Queue()
        saved = {}
        with _STRESS_ENV_LOCK:                   # children inherit the env: one BLAS thread each, set before spawn
            for k in STRESS_THREAD_ENV:
                saved[k] = os.environ.get(k)
                os.environ[k] = "1"
            try:
                for i in range(cpu_workers):
                    p = ctx.Process(target=_stress_cpu_worker, name="volt-stress-cpu-%d" % i, daemon=True,
                                    args=(i, self.stop_evt, self.q, seconds, use_numpy, self.low_priority))
                    p.start()
                    self.procs.append(p)
                    _stress_jobobj_assign(p.pid)
                per = int(ram_mb // max(1, ram_workers)) if ram_workers else 0
                for i in range(ram_workers):
                    p = ctx.Process(target=_stress_ram_worker, name="volt-stress-ram-%d" % i, daemon=True,
                                    args=(100 + i, self.stop_evt, self.q, per, seconds, self.low_priority))
                    p.start()
                    self.procs.append(p)
                    _stress_jobobj_assign(p.pid)
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def _threads(self, cpu_workers, ram_workers, ram_mb, seconds, use_numpy):
        self.threads_mode = True
        self.stop_evt = threading.Event()
        self.q = queue.Queue()
        self.procs = []
        per = int(ram_mb // max(1, ram_workers)) if ram_workers else 0
        for i in range(cpu_workers):
            th = threading.Thread(target=_stress_cpu_worker, name="volt-stress-cpu-%d" % i, daemon=True,
                                  args=(i, self.stop_evt, self.q, seconds, use_numpy, False))
            th.start()
            self.procs.append(th)
        for i in range(ram_workers):
            th = threading.Thread(target=_stress_ram_worker, name="volt-stress-ram-%d" % i, daemon=True,
                                  args=(100 + i, self.stop_evt, self.q, per, seconds, False))
            th.start()
            self.procs.append(th)

    def start(self, cpu_workers, ram_workers, ram_mb, seconds, use_numpy, job=None, ready_timeout=40.0):
        """Start the workers and wait until each one reports ready (spawn children re-import the module). If the
        processes cannot start (no __file__, blocked spawn), fall back to threads and say so."""
        with _STRESS_LOCK:
            _STRESS_POOLS.append(self)
        want = cpu_workers + ram_workers
        if want <= 0:
            return 0
        deadline_s = seconds + 30                 # workers stop by themselves after this even if we vanish
        try:
            self._spawn(cpu_workers, ram_workers, ram_mb, deadline_s, use_numpy)
        except Exception as e:
            log("stress: process spawn failed (%r), using threads" % e, level="warn")
            self.notes.append(L("Worker processes could not start (%s); threads were used, so the CPU load is lower."
                                % str(e)[:120],
                                "Os processos de trabalho não iniciaram (%s); foram usadas threads, então a carga de "
                                "CPU é menor." % str(e)[:120]))
            self._kill_all()
            self._threads(cpu_workers, ram_workers, ram_mb, deadline_s, use_numpy)
        t_end = time.time() + ready_timeout
        backlog = []
        while len(self.ready) < want and time.time() < t_end:
            if job_cancelled(job):
                break
            backlog.extend(self.poll(0.25, _keep=False))
            if not self.threads_mode:
                dead = [p for p in self.procs if not p.is_alive()]
                if dead and len(self.ready) + len(dead) >= want and len(self.ready) < want:
                    break
        self._backlog = backlog
        if len(self.ready) < want and not self.threads_mode and not job_cancelled(job):
            n_ready = len(self.ready)
            log("stress: only %d of %d workers became ready; switching to threads" % (n_ready, want), level="warn")
            self.notes.append(L("Only %d of %d worker processes started; threads were used instead (lower load)."
                                % (n_ready, want),
                                "Só %d de %d processos de trabalho iniciaram; foram usadas threads (carga menor)."
                                % (n_ready, want)))
            self._kill_all()
            self.ready = {}
            self._threads(cpu_workers, ram_workers, ram_mb, deadline_s, use_numpy)
            t_end = time.time() + 20
            while len(self.ready) < want and time.time() < t_end and not job_cancelled(job):
                self._backlog.extend(self.poll(0.25, _keep=False))
        return len(self.ready)

    def poll(self, timeout, _keep=True):
        """Drain worker messages for up to `timeout` seconds. Returns data messages ("cpu"/"ram")."""
        out = []
        if _keep and getattr(self, "_backlog", None):
            out.extend(self._backlog)
            self._backlog = []
        if self.q is None:
            time.sleep(max(0.0, timeout))
            return out
        deadline = time.time() + max(0.0, timeout)
        while True:
            left = deadline - time.time()
            try:
                m = self.q.get(timeout=max(0.01, min(0.25, left))) if left > 0 else self.q.get_nowait()
            except Exception:
                if time.time() >= deadline:
                    break
                continue
            kind = m[0]
            if kind == "ready":
                self.ready[m[1]] = {"mode": m[2], "info": m[3]}
            elif kind == "err":
                self.errors.append("worker %s: %s" % (m[1], m[2]))
            elif kind == "end":
                self.ended.add(m[1])
            else:
                out.append(m)
            if time.time() >= deadline:
                break
        return out

    def alive_count(self):
        return sum(1 for p in self.procs if p.is_alive())

    def _kill_all(self):
        if self.stop_evt is not None:
            try:
                self.stop_evt.set()
            except Exception:
                pass
        for p in self.procs:
            if hasattr(p, "terminate"):
                try:
                    if p.is_alive():
                        p.terminate()
                except Exception:
                    pass
        for p in self.procs:
            if hasattr(p, "terminate"):
                try:
                    p.join(2)
                    if p.is_alive():
                        p.kill()
                        p.join(1)
                except Exception:
                    pass
        self.procs = []

    def stop(self, drain_s=2.0):
        """Signal stop, keep draining (so children can flush their queue and exit), join, then terminate/kill."""
        tail = []
        if self.stop_evt is not None:
            try:
                self.stop_evt.set()
            except Exception:
                pass
        t_end = time.time() + drain_s
        while time.time() < t_end:
            tail.extend(self.poll(0.1, _keep=False))
            if not any(p.is_alive() for p in self.procs):
                break
        for p in self.procs:
            try:
                p.join(1.0)
            except Exception:
                pass
        survivors = [p for p in self.procs if hasattr(p, "terminate") and p.is_alive()]
        if survivors:
            log("stress: %d worker(s) did not exit, terminating" % len(survivors), level="warn")
            self._kill_all()
        if self.q is not None and not self.threads_mode:
            try:
                self.q.close()
                self.q.join_thread()
            except Exception:
                pass
        with _STRESS_LOCK:
            if self in _STRESS_POOLS:
                _STRESS_POOLS.remove(self)
        return tail


# ---------------------------------------------------------------------------
# Memory sizing for the RAM test
# ---------------------------------------------------------------------------

def _stress_mem_info():
    """{total, avail, commit_avail} in bytes (commit_avail None when unknown)."""
    if HAVE_PSUTIL:
        try:
            vm = psutil.virtual_memory()
            sw = psutil.swap_memory()
            return {"total": int(vm.total), "avail": int(vm.available), "commit_avail": int(vm.available + sw.free)}
        except Exception:
            pass
    if IS_WIN:
        try:
            class _MSX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                            ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                            ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                            ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                            ("ullAvailExtendedVirtual", ctypes.c_uint64)]
            st = _MSX()
            st.dwLength = ctypes.sizeof(_MSX)
            if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(st)):
                return {"total": int(st.ullTotalPhys), "avail": int(st.ullAvailPhys),
                        "commit_avail": int(st.ullAvailPageFile)}
        except Exception:
            pass
    try:
        info = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    info[parts[0].rstrip(":")] = int(parts[1]) * 1024
        return {"total": info.get("MemTotal", 0), "avail": info.get("MemAvailable", 0),
                "commit_avail": info.get("MemAvailable", 0) + info.get("SwapFree", 0)}
    except Exception:
        return {"total": 0, "avail": 0, "commit_avail": None}


def stress_ram_plan(requested_mb=None):
    """MB to test: up to 70 % of available RAM, never more than 75 % of total, and checked against the commit limit
    (his pagefile is small). A request is clamped to the same ceiling."""
    mi = _stress_mem_info()
    avail_mb = mi["avail"] / 1048576.0
    ceiling = min(avail_mb * 0.70, (mi["total"] / 1048576.0) * 0.75 if mi["total"] else avail_mb * 0.70)
    if mi.get("commit_avail"):
        ceiling = min(ceiling, mi["commit_avail"] / 1048576.0 - 1024)
    ceiling = max(64, int(ceiling))
    mb = ceiling if not requested_mb else int(clamp(int(requested_mb), 16, ceiling))
    return {"mb": mb, "ceiling_mb": ceiling, "avail_mb": int(avail_mb), "total_mb": int(mi["total"] / 1048576.0)}


# ---------------------------------------------------------------------------
# Telemetry helpers
# ---------------------------------------------------------------------------

def stress_reason_bits(v):
    """NVML clocks_event_reasons as an int, from an int, a hex/decimal string, a list of names/ints or a dict."""
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if not s or s in ("n/a", "[n/a]", "none", "[not supported]"):
            return None
        try:
            return int(s, 16) if s.startswith("0x") else int(float(s))
        except ValueError:
            key = re.sub(r"[^a-z0-9]", "", s)
            return _STRESS_REASON_ALIASES.get(key)
    if isinstance(v, dict):
        bits = 0
        for k, on in v.items():
            if on:
                bits |= stress_reason_bits(k) or 0
        return bits
    if isinstance(v, (list, tuple, set)):
        bits = 0
        for item in v:
            bits |= stress_reason_bits(item) or 0
        return bits
    return None


def stress_reason_names(bits):
    if bits is None:
        return []
    return [name for bit, name in STRESS_REASON_BITS if bits & bit]


def _stress_pick(d, *keys):
    for k in keys:
        v = d.get(k)
        if v is not None:
            return v
    return None


def _stress_norm_sample(raw):
    """Map a sensors_sample() dict (or a v2 sample) to the stress sample keys."""
    raw = raw if isinstance(raw, dict) else {}
    s = {}
    for key, alts in (("cpu_util", ("cpu_util", "cpu")), ("cpu_eff_mhz", ("cpu_eff_mhz", "cpu_eff_p_mhz")),
                      ("gpu_util", ("gpu_util",)), ("gpu_clock", ("gpu_clock",)), ("gpu_mem_clock", ("gpu_mem_clock",)),
                      ("gpu_temp", ("gpu_temp",)), ("gpu_power_w", ("gpu_power_w", "gpu_power")),
                      ("gpu_power_limit_w", ("gpu_power_limit_w", "gpu_power_limit")),
                      ("ram_used_gb", ("ram_used_gb",)),
                      ("cpu_temp_c", ("cpu_temp_c", "cpu_temp", "cpu_package_c")),
                      ("cpu_power_w", ("cpu_power_w", "cpu_package_w"))):
        v = safe_float(_stress_pick(raw, *alts))
        if v is not None:
            s[key] = round(v, 2)
    bits = stress_reason_bits(_stress_pick(raw, "gpu_reasons_mask", "gpu_reasons_bits", "gpu_reasons"))
    if bits is not None:
        s["gpu_reasons"] = bits
    return s


def _stress_sample(phase, t):
    raw = {}
    try:
        raw = sensors_sample() or {}
    except Exception as e:
        _stress_warn_once("sensors_sample", "stress: sensors_sample unavailable: %r" % e)
    s = _stress_norm_sample(raw)
    s["phase"] = phase
    s["t"] = t
    return s


def _stress_nv_limits():
    """{enforced_w, default_w, max_w} from nvidia-smi (each field queried defensively), then gpu_info()."""
    out = {"enforced_w": None, "default_w": None, "max_w": None}
    try:
        rows = nvsmi_query(["enforced.power.limit", "power.default_limit", "power.max_limit"]) or []
        if rows:
            r = rows[0] or {}
            out["enforced_w"] = safe_float(r.get("enforced.power.limit"))
            out["default_w"] = safe_float(r.get("power.default_limit"))
            out["max_w"] = safe_float(r.get("power.max_limit"))
    except Exception as e:
        _stress_warn_once("nvsmi_query", "stress: nvsmi_query failed: %r" % e)
    if out["default_w"] is None or out["max_w"] is None:
        try:
            gi = gpu_info() or {}
            out["enforced_w"] = out["enforced_w"] or safe_float(gi.get("enforced_power_w"))
            out["default_w"] = out["default_w"] or safe_float(gi.get("power_default_w"))
            out["max_w"] = out["max_w"] or safe_float(gi.get("power_max_w"))
        except Exception:
            pass
    return out


def _stress_has_nvidia():
    try:
        if not nvsmi_path():
            return False
        rows = nvsmi_query(["name"]) or []
        return any((r or {}).get("name") for r in rows)
    except Exception:
        return False


def stress_renderer_is_discrete(renderer):
    r = (renderer or "").lower()
    return any(x in r for x in ("nvidia", "geforce", "rtx", "gtx", "quadro", "radeon rx", "radeon pro", "arc a"))


def _stress_tdr_count(since_epoch):
    """Display driver resets (System log, provider Display, Event 4101) since the test started. None = unknown."""
    if not IS_WIN or DEMO:
        return None
    try:
        ms = int(max(1.0, time.time() - since_epoch + 60.0) * 1000)
        xq = "*[System[Provider[@Name='Display'] and (EventID=4101) and TimeCreated[timediff(@SystemTime) <= %d]]]" % ms
        rc, out, _err = run([sys_exe("wevtutil.exe"), "qe", "System", "/q:" + xq, "/c:20", "/rd:true", "/f:xml"],
                            timeout=20)
        if rc != 0:
            return None
        return (out or "").count("<Event ")
    except Exception:
        log_exc("stress: TDR event query")
        return None


# ---------------------------------------------------------------------------
# TEMPORARY change: GPU preference for msedge.exe, only when Edge rendered the page on the iGPU. It goes through the
# central journal (25_journal, kind reg_pair, temporary=True: write-ahead, read back, 3-way revert), is reverted at
# the end of the run (also on cancel), by stress_shutdown() at exit, and by journal_cleanup_temporary()/
# stress_cleanup_temporary() at the next start if VOLT died mid-test.
# ---------------------------------------------------------------------------

STRESS_TEMP_SOURCE = "stress:gpu_fallback"
_STRESS_TEMP_IDS = set()            # journal entry ids applied by this process for a GPU test in progress


def _stress_temp_gpu_pref_apply(exe):
    """Set GpuPreference=2 for msedge.exe for the duration of the GPU test. Returns the journal entry id when the
    change was applied and verified, "already" when it was already 2, else None."""
    if not IS_WIN or DRY_RUN:
        return None
    try:
        res = journal_apply_op("reg_pair", {"hive": "HKCU", "path": JR_GPU_PREF_PATH, "name": exe,
                                            "pair": "GpuPreference"}, "2", STRESS_TEMP_SOURCE,
                               label_l=L("Edge on the dedicated GPU during the GPU stress test (temporary)",
                                         "Edge na GPU dedicada durante o teste de estresse de GPU (temporário)"),
                               item="stress_gpu_pref", temporary=True)
    except Exception:
        log_exc("stress: temporary GPU preference")
        return None
    log("stress: temporary GpuPreference=2 for Edge: %s" % res.get("status"), target=anonymize_path(exe))
    if res.get("status") == "applied" and res.get("entry"):
        _STRESS_TEMP_IDS.add(res["entry"])
        return res["entry"]
    if res.get("status") == "already":
        return "already"
    return None


def stress_cleanup_temporary(own_only=False):
    """Revert TEMPORARY stress changes still applied in the journal. own_only: only those made by this process.
    Without own_only (server start), leftovers of a dead session are reverted, but never one a running GPU test of
    this process still needs. Returns [{id, status}]."""
    results = []
    try:
        entries = journal_entries()
    except Exception:
        return results
    with _STRESS_LOCK:
        busy = bool(_STRESS_GPU)
    for e in entries:
        if e.get("status") != "applied" or not e.get("temporary") or e.get("source") != STRESS_TEMP_SOURCE:
            continue
        eid = e.get("id")
        mine = eid in _STRESS_TEMP_IDS
        if own_only and not mine:
            continue
        if not own_only and mine and busy:
            continue
        try:
            r = journal_revert_entry(eid) or {}
        except Exception:
            log_exc("stress: temporary revert")
            r = {"result": "failed"}
        status = r.get("result")
        if status == "changed":
            log("stress: Edge GPU preference was changed by someone else during the test; left as is", level="warn")
        results.append({"id": eid, "status": status})
        if status != "failed":
            _STRESS_TEMP_IDS.discard(eid)
    return results


def stress_temp_pending():
    """TEMPORARY stress changes still applied (for the history endpoint / report)."""
    try:
        return [e for e in journal_entries() if e.get("status") == "applied" and e.get("temporary")
                and e.get("source") == STRESS_TEMP_SOURCE]
    except Exception:
        return []


def stress_shutdown():
    """Kill live workers, stop GPU pages and restore temporary changes made by this process (server exit / atexit)."""
    with _STRESS_LOCK:
        pools = list(_STRESS_POOLS)
        for st in _STRESS_GPU.values():
            st["stop"] = True
    for p in pools:
        try:
            p.stop(drain_s=0.5)
        except Exception:
            pass
    try:
        stress_cleanup_temporary(own_only=True)
    except Exception:
        pass


def _stress_atexit():
    try:
        stress_shutdown()
    except Exception:
        pass


def _stress_register_atexit():
    import atexit
    atexit.register(_stress_atexit)


_stress_register_atexit()


# ---------------------------------------------------------------------------
# GPU test orchestration (Edge window with the WebGL2 page)
# ---------------------------------------------------------------------------

def _stress_find_edge():
    if not IS_WIN:
        return None
    try:
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (0, winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe", 0,
                                        winreg.KEY_READ | view) as k:
                        v = str(winreg.QueryValueEx(k, "")[0]).strip().strip('"')
                        if v and os.path.isfile(v):
                            return v
                except OSError:
                    pass
    except Exception:
        pass
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            c = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.isfile(c):
                return c
    return None


def stress_gpu_profile_dir():
    return os.path.join(PATHS["browser"], "gpu")


def _stress_edge_pids(profile):
    """PIDs of msedge.exe processes started with our GPU profile (matched on --user-data-dir in the command line)."""
    if not IS_WIN:
        return []
    prof = os.path.normcase(os.path.abspath(profile)).rstrip("\\")
    out = []

    def match(cmdline):
        cl = os.path.normcase(cmdline or "")
        i = cl.find(prof)
        if i < 0:
            return False
        nxt = cl[i + len(prof): i + len(prof) + 1]
        return nxt in ("", '"', " ", "\\")
    if HAVE_PSUTIL:
        try:
            for p in psutil.process_iter(["pid", "name", "cmdline"]):
                name = (p.info.get("name") or "").lower()
                if name == "msedge.exe" and match(" ".join(p.info.get("cmdline") or [])):
                    out.append(int(p.info["pid"]))
            return out
        except Exception:
            out = []
    try:
        rows = ps_json("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
                       "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress", timeout=40)
        if isinstance(rows, dict):
            rows = [rows]
        for r in rows or []:
            if match(r.get("CommandLine")):
                out.append(int(r.get("ProcessId")))
    except Exception:
        log_exc("stress: edge process list")
    return out


def _stress_edge_close(profile, wait_s=6.0):
    """Close every Edge process of the GPU profile (tree kill), then wait until they are gone."""
    if not IS_WIN:
        return True
    pids = _stress_edge_pids(profile)
    if not pids:
        return True
    for pid in pids:
        try:
            run([sys_exe("taskkill.exe"), "/PID", str(int(pid)), "/T", "/F"], timeout=15)
        except Exception:
            pass
    t_end = time.time() + wait_s
    while time.time() < t_end:
        if not _stress_edge_pids(profile):
            return True
        time.sleep(0.5)
    log("stress: Edge GPU window processes still alive after kill", level="warn")
    return False


def _stress_gpu_url(path):
    """Full URL for the GPU window. The window has its own Edge profile (no cookie yet), so it goes through /auth with
    next=<path>: srv_window_url(path) from 80_server gives a one-time link; session.json is only a fallback."""
    try:
        u = srv_window_url(path)
        if u:
            return u
    except Exception:
        log_exc("stress: srv_window_url")
    sess = read_json(SESSION_FILE, {}) or {}
    port = safe_int(sess.get("port"))
    if not port:
        return None
    token = sess.get("token")
    if token:
        return "http://127.0.0.1:%d/auth?%s" % (port, urllib.parse.urlencode({"t": token, "next": path}))
    return "http://127.0.0.1:%d%s" % (port, path)


def stress_gpu_edge_args(edge, url, profile):
    """Edge command line for the GPU window. --force-high-performance-gpu puts the whole GPU process on the dGPU
    (S8, Chromium gpu_switches.cc); powerPreference alone does nothing on Windows. Own profile = own process."""
    return [edge, "--app=" + url, "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check",
            "--window-size=1280,760", "--force-high-performance-gpu", "--disable-frame-rate-limit",
            "--disable-gpu-vsync", "--disable-renderer-backgrounding", "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows"]


def _stress_gpu_launch(edge, url, profile):
    """Start the window. Edge de-elevates itself and the launched PID exits: never use it to track the window
    (the page's reports are the heartbeat)."""
    args = stress_gpu_edge_args(edge, url, profile)
    if _stress_is_admin():
        try:
            launch_run_deelevated(args, cwd=os.path.dirname(edge))
            return True
        except Exception as e:
            log("stress: de-elevated Edge launch failed (%s); launching directly (Edge de-elevates itself)" % e,
                level="warn")
    try:
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, cwd=os.path.dirname(edge))
        return True
    except Exception:
        log_exc("stress: Edge launch")
        return False


_STRESS_REPORT_NUM = ("t", "frames", "fps", "ft_p50", "ft_p95", "ft_p99", "ft_max", "gpu_ms_p50", "level", "passes",
                      "burn", "width", "height", "int_checks", "int_errors", "int_confirmed", "int_bad_words",
                      "float_checks", "float_errors", "float_confirmed", "float_bad_bytes", "variant_changes",
                      "mismatches_unfocused", "hidden_s", "unfocused_s", "warm_s", "level_max")
_STRESS_REPORT_BOOL = ("float_reliable", "int_golden_ok", "invalid", "lost", "final", "warm", "focused", "visible",
                       "self_limited", "timer_query")
_STRESS_REPORT_STR = ("renderer", "vendor", "invalid_reason", "int_mode", "fatal", "reason", "int_hash",
                      "float_ref_hash", "lang")


def _stress_clean_report(body):
    rep = {}
    for k in _STRESS_REPORT_NUM:
        v = safe_float(body.get(k))
        if v is not None and math.isfinite(v):
            rep[k] = round(v, 3)
    for k in _STRESS_REPORT_BOOL:
        if k in body and body.get(k) is not None:
            rep[k] = bool(body.get(k))
    for k in _STRESS_REPORT_STR:
        v = body.get(k)
        if v is not None:
            rep[k] = str(v)[:300]
    ev = body.get("events")
    if isinstance(ev, list):
        clean = []
        for e in ev[-60:]:
            if isinstance(e, dict):
                clean.append({"t": round(safe_float(e.get("t"), 0.0), 2), "type": str(e.get("type", ""))[:24]})
        rep["events"] = clean
    fb = body.get("first_bad")
    if isinstance(fb, dict):
        rep["first_bad"] = {str(k)[:20]: (v if isinstance(v, (int, float, bool)) else str(v)[:60])
                            for k, v in list(fb.items())[:8]}
    return rep


def stress_gpu_report(body):
    """Handler body for POST /api/stress/gpu/report. Stores the page report and answers with the load command
    (adaptive level, stop flag, live power for the page HUD)."""
    if not isinstance(body, dict):
        raise ApiError(400, L("Invalid report", "Relatório inválido"))
    rep = _stress_clean_report(body)
    rep["at"] = time.time()
    run_id = str(body.get("run") or "")[:40]
    with _STRESS_LOCK:
        st = _STRESS_GPU.get(run_id) if run_id else None
        if st is None:
            _STRESS_GPU_STANDALONE["last"] = rep
            return {"ok": True, "standalone": True, "cmd": {"stop": False}}
        st["reports"] += 1
        st["last"] = rep
        if st["first"] is None and (rep.get("renderer") or rep.get("fatal")):
            st["first"] = rep
        if rep.get("fatal"):
            st["fatal"] = rep["fatal"]
        if rep.get("lost"):
            st["lost"] = True
        if rep.get("final"):
            st["final"] = rep
        cmd = {"load": int(st["level"]), "stop": bool(st["stop"]), "power_w": st.get("power_w"),
               "limit_w": st.get("limit_w"), "temp_c": st.get("temp_c"), "clock_mhz": st.get("clock_mhz"),
               "remaining_s": st.get("remaining_s"), "fixed": bool(st.get("fixed"))}
    return {"ok": True, "cmd": cmd}


def _stress_gpu_wait(st, key, timeout, job=None):
    t_end = time.time() + timeout
    while time.time() < t_end:
        with _STRESS_LOCK:
            if st.get(key) is not None or st.get("fatal"):
                return st.get(key)
        if job_cancelled(job):
            return None
        time.sleep(0.25)
    return None


def _stress_gpu_start(job, rec, seconds, opts):
    """Open the GPU window, prove which adapter renders it, and fall back once to a TEMPORARY msedge.exe GPU
    preference when the renderer is not the NVIDIA card. Returns the run state or None (reason in rec notes)."""
    g = rec["gpu"]
    if not IS_WIN:
        g["status"] = "na"
        rec["notes"].append(L("GPU test needs Windows with Microsoft Edge; skipped here.",
                              "O teste de GPU precisa do Windows com o Microsoft Edge; ignorado aqui."))
        return None
    edge = _stress_find_edge()
    if not edge:
        g["status"] = "na"
        rec["notes"].append(L("Microsoft Edge was not found, so the GPU test could not open its window.",
                              "O Microsoft Edge não foi encontrado, então o teste de GPU não abriu a janela."))
        return None
    has_nv = _stress_has_nvidia()
    gl = opts.get("gpu_load", "auto")
    fixed = safe_int(gl) if str(gl).lower() != "auto" else None
    level = int(clamp(fixed or 3, 1, STRESS_GPU_MAX_LEVEL))
    run_id = uuid.uuid4().hex[:16]
    st = {"run": run_id, "reports": 0, "first": None, "last": None, "final": None, "fatal": None, "lost": False,
          "stop": False, "level": level, "fixed": bool(fixed), "level_max": level, "level_changed": time.time(),
          "power_w": None, "limit_w": None, "temp_c": None, "clock_mhz": None, "remaining_s": None,
          "started": time.time(), "profile": stress_gpu_profile_dir(), "edge": edge, "temp_entry": None}
    with _STRESS_LOCK:
        _STRESS_GPU[run_id] = st
    try:
        os.makedirs(st["profile"], exist_ok=True)
    except OSError:
        pass
    _stress_edge_close(st["profile"])
    lang = settings_get("lang", "pt")
    g.update({"run": run_id, "attempts": 0, "edge": anonymize_path(edge), "has_nvidia": has_nv})
    for attempt in (1, 2):
        g["attempts"] = attempt
        path = "/stress/gpu?" + urllib.parse.urlencode({"run": run_id, "s": int(seconds + 180), "load": st["level"],
                                                         "lang": lang})
        url = _stress_gpu_url(path)
        if not url:
            g["status"] = "na"
            rec["notes"].append(L("The GPU window needs the VOLT server running (no session file).",
                                  "A janela de GPU precisa do servidor do VOLT rodando (sem arquivo de sessão)."))
            break
        job_progress(job, 2, L("Opening the GPU test window (attempt %d)" % attempt,
                               "Abrindo a janela do teste de GPU (tentativa %d)" % attempt))
        if not _stress_gpu_launch(edge, url, st["profile"]):
            g["status"] = "na"
            rec["notes"].append(L("Edge could not be started for the GPU test.",
                                  "Não foi possível abrir o Edge para o teste de GPU."))
            break
        first = _stress_gpu_wait(st, "first", float(opts.get("gpu_timeout_s", 40)), job)
        if st.get("fatal"):
            g["status"] = "error"
            g["fatal"] = st["fatal"]
            rec["notes"].append(L("The GPU page failed to start: %s" % st["fatal"][:160],
                                  "A página de GPU falhou ao iniciar: %s" % st["fatal"][:160]))
            break
        if not first:
            g["status"] = "error"
            rec["notes"].append(L("The GPU window did not report back (blocked, closed or very slow to start).",
                                  "A janela de GPU não respondeu (bloqueada, fechada ou muito lenta para abrir)."))
            break
        renderer = first.get("renderer") or ""
        g["renderer"] = renderer
        g["vendor"] = first.get("vendor")
        g["discrete"] = stress_renderer_is_discrete(renderer)
        if g["discrete"] or not has_nv:
            g["status"] = "running"
            return st
        if attempt == 2:
            g["status"] = "igpu"
            rec["notes"].append(L("Even with the temporary GPU preference, Edge rendered on '%s'. No GPU verdict."
                                  % renderer[:80],
                                  "Mesmo com a preferência de GPU temporária, o Edge renderizou em '%s'. Sem veredito "
                                  "de GPU." % renderer[:80]))
            break
        if DRY_RUN:
            g["status"] = "igpu"
            rec["notes"].append(L("Edge rendered on '%s'. In dry run VOLT does not set the temporary GPU preference."
                                  % renderer[:80],
                                  "O Edge renderizou em '%s'. No modo simulação o VOLT não aplica a preferência de GPU "
                                  "temporária." % renderer[:80]))
            break
        job_progress(job, 3, L("Edge used the integrated GPU; setting a temporary preference and retrying",
                               "O Edge usou a GPU integrada; aplicando preferência temporária e tentando de novo"))
        with _STRESS_LOCK:
            st["stop"] = True
        time.sleep(1.5)
        _stress_edge_close(st["profile"])
        entry = _stress_temp_gpu_pref_apply(edge)
        if entry == "already":
            g["status"] = "igpu"
            rec["notes"].append(L("Edge already prefers the dedicated GPU in Windows settings but still rendered on the "
                                  "integrated one. No GPU verdict.",
                                  "O Edge já prefere a GPU dedicada nas configurações do Windows, mas mesmo assim "
                                  "renderizou na integrada. Sem veredito de GPU."))
            break
        if not entry:
            g["status"] = "igpu"
            rec["notes"].append(L("Could not set the temporary GPU preference for Edge. No GPU verdict.",
                                  "Não foi possível aplicar a preferência de GPU temporária no Edge. Sem veredito de "
                                  "GPU."))
            break
        st["temp_entry"] = entry
        g["temp_pref_used"] = True
        with _STRESS_LOCK:
            st.update(first=None, last=None, final=None, stop=False, reports=0)
    return st if g.get("status") == "running" else _stress_gpu_abort(st)


def _stress_gpu_abort(st):
    with _STRESS_LOCK:
        st["stop"] = True
    time.sleep(1.0)
    _stress_edge_close(st["profile"])
    with _STRESS_LOCK:
        _STRESS_GPU.pop(st["run"], None)
    return None


def _stress_gpu_adapt(st, s, limits, now_t):
    """Raise the page load until the GPU sits near its power limit (or reports the power-cap bit), back off when
    frames get slow (each draw must stay far below the 2 s Windows TDR watchdog)."""
    with _STRESS_LOCK:
        st["power_w"] = s.get("gpu_power_w")
        st["temp_c"] = s.get("gpu_temp")
        st["clock_mhz"] = s.get("gpu_clock")
        lim = limits.get("enforced_w") or s.get("gpu_power_limit_w") or limits.get("default_w")
        st["limit_w"] = lim
        if st.get("fixed"):
            return
        rep = st.get("last") or {}
        if not rep.get("warm") or time.time() - st.get("level_changed", 0) < 3.0:
            return
        lvl = st["level"]
        ft = rep.get("ft_p50")
        p = s.get("gpu_power_w")
        bits = s.get("gpu_reasons") or 0
        if ft and ft > 110 and lvl > 1:
            lvl -= 1
        elif p is not None and lim:
            if p < 0.93 * lim and not (bits & 0x4) and lvl < STRESS_GPU_MAX_LEVEL and (not ft or ft < 70):
                lvl += 1
        elif p is None and lvl < 8 and (not ft or ft < 50):
            lvl += 1
        if lvl != st["level"]:
            st["level"] = lvl
            st["level_changed"] = time.time()
            st["level_max"] = max(st["level_max"], lvl)


def _stress_gpu_finish(st, rec):
    """Tell the page to stop, collect the final report, close the window and drop the run state."""
    with _STRESS_LOCK:
        st["stop"] = True
    _stress_gpu_wait(st, "final", 6.0)
    time.sleep(1.0)                               # the page closes its own window after the final report
    _stress_edge_close(st["profile"])
    with _STRESS_LOCK:
        _STRESS_GPU.pop(st["run"], None)
        final = st.get("final") or st.get("last") or {}
    g = rec["gpu"]
    g["page"] = final
    g["final_received"] = st.get("final") is not None
    g["level_max"] = st.get("level_max")
    g["lost"] = bool(st.get("lost") or final.get("lost"))
    g["invalid"] = bool(final.get("invalid"))
    g["invalid_reason"] = final.get("invalid_reason") or ""
    if g["lost"]:
        g["tdr_events"] = _stress_tdr_count(st["started"])
    if g.get("status") == "running":
        g["status"] = "done"


# ---------------------------------------------------------------------------
# Main entry: stress_run(job, kind, seconds, opts)
# ---------------------------------------------------------------------------

def _stress_new_record(kind, seconds, opts):
    hw = {}
    try:
        h = hw_detect() or {}
        gpus = h.get("gpus") or []
        hw = {"cpu": h.get("cpu"), "threads": h.get("threads"),
              "gpu": next((x.get("name") for x in gpus if x.get("discrete")), (gpus[0].get("name") if gpus else None)),
              "ram_gb": h.get("ram_gb")}
    except Exception:
        hw = {"cpu": None}
    return {"id": "s%s" % ts_compact(), "version": APP_VERSION, "kind": kind, "seconds": seconds, "duration": 0,
            "when": now_iso(), "demo": bool(DEMO), "dry": bool(DRY_RUN), "stopped": False,
            "low_priority": bool(opts.get("low_priority", True)), "numpy": False, "cpu_mode": None,
            "cpu_workers": 0, "ram_workers": 0, "ram_mb": 0, "ram_tested_mb": 0, "ram_passes": 0,
            "threads_mode": False, "hw": hw, "limits": {}, "samples": [], "per_worker": [],
            "errors": {"cpu": 0, "ram": 0, "gpu": 0}, "checks": {"cpu": 0, "ram_gb": 0.0},
            "gpu": {"status": "off" if kind in ("cpu", "ram") else "pending"}, "notes": [], "worker_errors": []}


def _stress_live_set(**kw):
    with _STRESS_LOCK:
        _STRESS_LIVE.update(kw)


def stress_run(job, kind="combo", seconds=60, opts=None):
    """Job function. kind: cpu | ram | gpu | combo (CPU + GPU, the whole-laptop heat test) | full (CPU + RAM + GPU).
    opts: low_priority (default True), gpu_load ("auto" or 1..16), ram_mb, cpu_workers, idle_s, gpu_timeout_s,
    real (run real CPU/RAM workers even in demo; tests only). Returns the saved record."""
    opts = dict(opts or {})
    kind = str(kind or "combo").lower()
    if kind not in STRESS_KINDS:
        raise ApiError(400, L("Unknown stress test kind: %s" % kind, "Tipo de teste de estresse desconhecido: %s" % kind))
    want_cpu = kind in ("cpu", "combo", "full")
    want_ram = kind in ("ram", "full")
    want_gpu = kind in ("gpu", "combo", "full")
    seconds = int(clamp(safe_int(seconds, 60) or 60, 30 if want_gpu else 5, 3600))
    if DEMO and not opts.get("real"):
        rec = _stress_demo_run(job, kind, seconds, opts)
        stress_save(rec)
        return rec
    try:
        stress_cleanup_temporary()
    except Exception:
        log_exc("stress: cleanup before run")
    rec = _stress_new_record(kind, seconds, opts)
    if want_gpu and DEMO:
        rec["gpu"]["status"] = "na"
        want_gpu = False
    threads = os.cpu_count() or 4
    cpu_workers = 0
    if want_cpu:
        cpu_workers = threads - (1 if want_gpu else 0) - (2 if want_ram else 0)
        cpu_workers = int(clamp(safe_int(opts.get("cpu_workers"), cpu_workers) or cpu_workers, 1, max(1, threads)))
    ram_workers = min(4, max(1, threads // 4)) if want_ram else 0
    ram_plan = stress_ram_plan(opts.get("ram_mb")) if want_ram else {"mb": 0}
    rec.update(numpy=bool(HAVE_NUMPY), cpu_workers=cpu_workers, ram_workers=ram_workers, ram_mb=ram_plan["mb"],
               ram_plan=ram_plan if want_ram else None)
    if want_cpu and not HAVE_NUMPY:
        rec["notes"].append(L("numpy is not installed: the CPU test used the light pure-Python check, which heats the "
                              "CPU much less than the numpy matrix test.",
                              "O numpy não está instalado: o teste de CPU usou a checagem leve em Python puro, que "
                              "esquenta bem menos a CPU do que o teste de matrizes do numpy."))
    title = L("Stress test %s (%d s)" % (kind.upper(), seconds), "Teste de estresse %s (%d s)" % (kind.upper(), seconds))
    _stress_live_set(job=(job or {}).get("id"), kind=kind, t=0, seconds=seconds, sample=None, started=now_iso())
    pool = None
    gst = None
    sensors_on = False
    i = 0
    per_worker = {}
    wid_seen = set()
    t_load0 = time.time()

    def absorb(msgs):
        flops, nbytes_sum = 0.0, 0
        for m in msgs:
            if m[0] == "cpu":
                _k, wid, work, errs, checks = m
                flops += work
                rec["errors"]["cpu"] += int(errs)
                rec["checks"]["cpu"] += int(checks)
                per_worker[wid] = per_worker.get(wid, 0.0) + work
                wid_seen.add(wid)
            elif m[0] == "ram":
                _k, wid, nbytes, errs, passes = m
                nbytes_sum += nbytes
                rec["errors"]["ram"] += int(errs)
                rec["ram_passes"] = max(rec["ram_passes"], int(passes))
        return flops, nbytes_sum
    try:
        try:
            sensors_start(1000)
            sensors_on = True
        except Exception as e:
            _stress_warn_once("sensors_start", "stress: sensors_start unavailable: %r" % e)
        idle_s = int(clamp(safe_int(opts.get("idle_s"), 5), 0, 30))
        for k in range(idle_s):
            if job_cancelled(job):
                break
            job_progress(job, 1, L("Measuring idle baseline", "Medindo o PC em repouso"))
            time.sleep(1.0)
            rec["samples"].append(_stress_sample("idle", k - idle_s))
        rec["limits"] = _stress_nv_limits() if (want_gpu or IS_WIN) else {}
        if want_gpu and not job_cancelled(job):
            gst = _stress_gpu_start(job, rec, seconds, opts)
        if (cpu_workers or ram_workers) and not job_cancelled(job):
            job_progress(job, 4, L("Starting %d worker processes" % (cpu_workers + ram_workers),
                                   "Iniciando %d processos de trabalho" % (cpu_workers + ram_workers)))
            pool = StressPool(low_priority=opts.get("low_priority", True))
            pool.start(cpu_workers, ram_workers, ram_plan["mb"], seconds, HAVE_NUMPY, job=job)
            rec["threads_mode"] = pool.threads_mode
            rec["notes"].extend(pool.notes)
            modes = set(v["mode"] for w, v in pool.ready.items() if w < 100)
            rec["cpu_mode"] = "numpy" if modes == {"numpy"} else ("python" if modes else None)
            rec["cpu_exact"] = all(bool(v["info"]) for w, v in pool.ready.items() if w < 100) if modes else None
            rec["ram_tested_mb"] = round(sum(safe_float(v["info"], 0.0) for w, v in pool.ready.items() if w >= 100), 1)
        t_load0 = time.time()
        gpu_t0 = time.time()
        ram_bytes_total = 0
        while not job_cancelled(job):
            target = t_load0 + i + 1
            flops, ram_bytes = 0.0, 0
            while True:
                left = target - time.time()
                if left <= 0:
                    break
                if pool:
                    df, db = absorb(pool.poll(min(0.25, left)))
                    flops += df
                    ram_bytes += db
                else:
                    time.sleep(min(0.25, max(0.0, left)))
            i += 1
            s = _stress_sample("load" if i > 5 else "ramp", i)
            if cpu_workers:
                if rec.get("cpu_mode") == "python":
                    s["cpu_units"] = round(flops, 1)
                else:
                    s["gflops"] = round(flops / 1e9, 2)
            if ram_workers:
                s["ram_gbs"] = round(ram_bytes / 1e9, 2)
                ram_bytes_total += ram_bytes
            if gst is not None:
                with _STRESS_LOCK:
                    rep = dict(gst.get("last") or {})
                    gst["remaining_s"] = max(0, seconds - i)
                if rep:
                    s["gpu_fps"] = rep.get("fps")
                    s["gpu_ft_p50"] = rep.get("ft_p50")
                    s["gpu_ft_p99"] = rep.get("ft_p99")
                    s["gpu_level"] = rep.get("level")
                    s["gpu_checks"] = int(rep.get("int_checks", 0) + rep.get("float_checks", 0))
                    s["gpu_errors"] = int(rep.get("int_errors", 0) + rep.get("float_errors", 0))
                    s["gpu_report_age_s"] = round(time.time() - rep.get("at", time.time()), 1)
                _stress_gpu_adapt(gst, s, rec["limits"], time.time() - gpu_t0)
                if gst.get("lost") and "lost_noted" not in gst:
                    gst["lost_noted"] = True
                    rec["notes"].append(L("The GPU page lost its WebGL context at t=%d s (driver reset or browser "
                                          "GPU process restart)." % i,
                                          "A página de GPU perdeu o contexto WebGL em t=%d s (reset do driver ou "
                                          "reinício do processo de GPU do navegador)." % i))
            s["errors"] = rec["errors"]["cpu"] + rec["errors"]["ram"] + s.get("gpu_errors", 0)
            rec["samples"].append(s)
            _stress_live_set(t=i, sample=s)
            emit("stress", {"job": (job or {}).get("id"), "kind": kind, "seconds": seconds, "sample": s})
            job_progress(job, 5 + int(93 * i / float(seconds)),
                         L("%s load, %d s left" % (kind.upper(), max(0, seconds - i)),
                           "Carga %s, faltam %d s" % (kind.upper(), max(0, seconds - i))))
            if i >= seconds:
                break
            if pool and not pool.threads_mode and pool.procs and pool.alive_count() == 0 and i > 3:
                rec["notes"].append(L("All worker processes ended early at t=%d s." % i,
                                      "Todos os processos de trabalho terminaram antes da hora em t=%d s." % i))
                absorb(pool.stop())
                rec["worker_errors"] = pool.errors[:5]
                pool = None
        rec["checks"]["ram_gb"] = round(ram_bytes_total / 1e9, 1)
    finally:
        if pool is not None:
            try:
                absorb(pool.stop())
                rec["worker_errors"] = pool.errors[:5]
            except Exception:
                log_exc("stress: pool stop")
        if gst is not None:
            try:
                _stress_gpu_finish(gst, rec)
            except Exception:
                log_exc("stress: gpu finish")
        try:
            res = stress_cleanup_temporary(own_only=True)
            if res:
                rec["gpu"]["temp_restore"] = res
        except Exception:
            log_exc("stress: temporary restore")
        if sensors_on:
            try:
                sensors_stop()
            except Exception:
                pass
        _stress_live_set(job=None, kind=None, t=None, sample=None)
    rec["duration"] = i
    rec["stopped"] = i < seconds
    secs = max(1.0, time.time() - t_load0)
    rec["per_worker"] = [{"wid": w, "gflops": round(per_worker[w] / 1e9 / secs, 2)}
                         for w in sorted(per_worker)] if rec.get("cpu_mode") == "numpy" else []
    rec["workers_seen"] = len(wid_seen)
    final = (rec["gpu"].get("page") or {})
    rec["errors"]["gpu"] = int(final.get("int_errors", 0) + final.get("float_errors", 0))
    rec["title"] = title
    stress_analyze(rec)
    stress_save(rec)
    _stress_note_health(rec)
    return rec


def stress_ab_measure(job, seconds=60, opts=None):
    """Steady combined CPU + GPU load for the Tune Lab (45_bench lab_ab "combo" workload). Fixed GPU load level (no
    adaptation, so both A/B arms see the same work), CPU workers on all threads but one, no verdicts, no history.
    -> {metric: "gpu_fps"|"cpu_ops", value, cpu_eff_mhz, gpu_power_w, valid, reason: L, n, seconds, ...}.
    valid False (with the reason) when the GPU window cannot run, so the lab falls back to a CPU-only load."""
    opts = dict(opts or {})
    seconds = int(clamp(safe_int(seconds, 60) or 60, 10, 1800))
    if DEMO or not IS_WIN:
        rnd = random.Random()
        time.sleep(0.05)
        return {"metric": "gpu_fps", "value": round(95.0 * (1.0 + rnd.gauss(0, 0.008)), 2),
                "cpu_eff_mhz": round(2430.0 * (1.0 + rnd.gauss(0, 0.006))), "gpu_power_w": round(79.4 + rnd.gauss(0, 0.3), 1),
                "cpu_gflops": round(81.0 * (1.0 + rnd.gauss(0, 0.01)), 2), "valid": True, "simulated": True,
                "seconds": seconds, "n": seconds,
                "reason": L("Simulated combined load (demo / not Windows).",
                            "Carga combinada simulada (demonstração / fora do Windows).")}
    level = int(clamp(safe_int(opts.get("gpu_load"), 4) or 4, 1, STRESS_GPU_MAX_LEVEL))
    rec = _stress_new_record("combo", seconds, opts)          # scratch record: never analyzed nor saved
    settle = min(5, seconds // 4)
    fps, mhz, pw, flops = [], [], [], 0.0
    measured_s = 0
    gst = pool = None
    sensors_on = False
    out = {"metric": "gpu_fps", "value": 0.0, "cpu_eff_mhz": None, "gpu_power_w": None, "valid": False,
           "seconds": seconds, "n": 0, "gpu_level": level}
    try:
        try:
            sensors_start(1000)
            sensors_on = True
        except Exception:
            pass
        rec["limits"] = _stress_nv_limits()
        gst = _stress_gpu_start(job, rec, seconds + 30, {"gpu_load": level,
                                                         "gpu_timeout_s": opts.get("gpu_timeout_s", 40)})
        if gst is None:
            why = (rec["notes"][-1] if rec["notes"] else
                   L("The GPU test window could not run.", "A janela do teste de GPU não pôde rodar."))
            out["reason"] = why
            return out
        threads = os.cpu_count() or 4
        pool = StressPool(low_priority=True)
        pool.start(max(1, threads - 1), 0, 0, seconds + 30, HAVE_NUMPY, job=job)
        t0 = time.time()
        i = 0
        while i < seconds and not job_cancelled(job):
            target = t0 + i + 1
            while True:
                left = target - time.time()
                if left <= 0:
                    break
                for m in pool.poll(min(0.25, left)):
                    if m[0] == "cpu" and i >= settle:
                        flops += m[2]
            i += 1
            s = _stress_sample("load", i)
            _stress_gpu_adapt(gst, s, rec["limits"], i)
            with _STRESS_LOCK:
                rep = dict(gst.get("last") or {})
                gst["remaining_s"] = max(0, seconds - i)
            if i > settle:
                measured_s += 1
                if rep.get("warm") and time.time() - rep.get("at", 0) < 2.5 and rep.get("fps"):
                    fps.append(float(rep["fps"]))
                if s.get("cpu_eff_mhz") is not None:
                    mhz.append(s["cpu_eff_mhz"])
                if s.get("gpu_power_w") is not None:
                    pw.append(s["gpu_power_w"])
            job_progress(job, int(100 * i / float(seconds)), L("Combined load, %d s left" % (seconds - i),
                                                               "Carga combinada, faltam %d s" % (seconds - i)))
    finally:
        if pool is not None:
            try:
                pool.stop()
            except Exception:
                log_exc("stress_ab_measure: pool stop")
        if gst is not None:
            try:
                _stress_gpu_finish(gst, rec)
            except Exception:
                log_exc("stress_ab_measure: gpu finish")
        try:
            stress_cleanup_temporary(own_only=True)
        except Exception:
            pass
        if sensors_on:
            try:
                sensors_stop()
            except Exception:
                pass
    page = (rec.get("gpu") or {}).get("page") or {}
    out.update(cpu_eff_mhz=round(_stress_mean(mhz), 1) if mhz else None,
               gpu_power_w=round(_stress_mean(pw), 1) if pw else None, n=len(fps),
               cpu_gflops=round(flops / 1e9 / max(1, measured_s), 2) if flops else None,
               renderer=(rec.get("gpu") or {}).get("renderer"))
    if job_cancelled(job):
        out["reason"] = L("Cancelled.", "Cancelado.")
        return out
    if page.get("invalid") or (rec.get("gpu") or {}).get("lost"):
        out["reason"] = L("The GPU window was hidden, lost focus with a mismatch, or lost its GPU context.",
                          "A janela de GPU foi escondida, perdeu o foco com divergência ou perdeu o contexto de GPU.")
    elif len(fps) < max(3, (seconds - settle) // 2):
        out["reason"] = L("Too few GPU frame reports (%d) to measure." % len(fps),
                          "Poucos relatórios de quadros da GPU (%d) para medir." % len(fps))
        if out.get("cpu_gflops"):
            out.update(metric="cpu_ops", value=out["cpu_gflops"])
    else:
        out.update(value=round(_stress_mean(fps), 2), valid=True,
                   reason=L("Mean GPU frames/s under a fixed combined load (level %d)." % level,
                            "Média de quadros/s da GPU sob carga combinada fixa (nível %d)." % level))
    return out


# ---------------------------------------------------------------------------
# Analysis and verdicts (pure functions; also accept v2-style samples)
# ---------------------------------------------------------------------------

def _stress_vals(samples, *keys):
    out = []
    for s in samples:
        out.append(safe_float(_stress_pick(s, *keys)))
    return out


def _stress_med(vals):
    v = [x for x in vals if x is not None]
    return float(statistics.median(v)) if v else None


def _stress_mean(vals):
    v = [x for x in vals if x is not None]
    return float(sum(v)) / len(v) if v else None


def stress_detect_turbo_step(ts, mhz, min_t=15, max_t=150, drop=0.15):
    """First one-step clock drop (> drop within 3 s after a stable 5 s plateau, between min_t and max_t, and still
    low 10 s later). That is the PL2 -> PL1 turbo window ending on Intel. -> {t, before_mhz, after_mhz, drop_pct}."""
    pts = [(t, v) for t, v in zip(ts, mhz) if t is not None and v]
    if len(pts) < 12:
        return None
    for i in range(5, len(pts) - 3):
        t = pts[i][0]
        if t < min_t or t > max_t:
            continue
        before = [v for _, v in pts[i - 5:i]]
        after = [v for _, v in pts[i:i + 3]]
        mb, ma = sum(before) / 5.0, sum(after) / 3.0       # ma: quick test that a drop starts here
        if mb <= 0:
            continue
        spread = (max(before) - min(before)) / mb
        if spread <= 0.10 and (mb - ma) / mb >= drop:
            nxt = [v for _, v in pts[i:i + 10]]
            level = statistics.median(nxt)                # the new level, not the half-second transition
            if level <= mb * (1.0 - drop * 0.8):
                return {"t": t, "before_mhz": int(round(mb)), "after_mhz": int(round(level)),
                        "drop_pct": round(100.0 * (mb - level) / mb, 1)}
    return None


def _stress_f(part, status, code, title, detail, evidence=None):
    return {"part": part, "status": status, "code": code, "title": title, "detail": detail, "evidence": evidence or {}}


def _stress_analyze_cpu(rec, load):
    ts = [s.get("t") for s in load]
    mhz = _stress_vals(load, "cpu_eff_mhz", "cpu_eff_p_mhz")
    gfl = _stress_vals(load, "gflops")
    temps = [v for v in _stress_vals(load, "cpu_temp_c", "cpu_temp") if v is not None]
    pts = [(t, v) for t, v in zip(ts, mhz) if v]
    summ = {}
    if len(pts) < 10:
        return summ, _stress_f("cpu", "na", "na", L("CPU clock: no data", "Clock da CPU: sem dados"),
                               L("No effective clock samples were collected, so VOLT cannot judge the CPU clock.",
                                 "Não houve amostras do clock efetivo, então o VOLT não consegue avaliar o clock da CPU."))
    vals = [v for _, v in pts]
    n = len(vals)
    early = _stress_med(vals[:min(10, n)])
    win = max(10, min(60, n // 3))
    sustained = _stress_med(vals[-win:])
    step = stress_detect_turbo_step([t for t, _ in pts], vals)
    temp_src = len(temps) >= 5 and (max(temps) - min(temps)) >= 2.0
    temp_max = max(temps) if temp_src else None
    hot = bool(temp_src and temp_max >= 95.0)
    summ.update(cpu_mhz_early=round(early) if early else None, cpu_mhz_sustained=round(sustained) if sustained else None,
                cpu_step=step, cpu_temp_max=temp_max, cpu_temp_source=temp_src,
                gflops_early=round(_stress_med(gfl[:10]) or 0, 1) if any(gfl) else None,
                gflops_sustained=round(_stress_med(gfl[-win:]) or 0, 1) if any(gfl) else None)
    if step:
        post = [v for t, v in pts if t >= step["t"] + 5]
    else:
        post = vals
    decline = None
    if len(post) >= 20:
        a, b = _stress_med(post[:10]), _stress_med(post[-10:])
        decline = (a - b) / a if a else None
    summ["cpu_decline_after_pct"] = round(100 * decline, 1) if decline is not None else None
    no_temp = L(" VOLT has no real CPU temperature source on this PC (the ACPI zones are fixed values); "
                "LibreHardwareMonitor running in the background would add one.",
                " O VOLT não tem uma fonte real de temperatura da CPU neste PC (as zonas ACPI são valores fixos); "
                "o LibreHardwareMonitor rodando em segundo plano resolveria isso.")
    ev = {"early_mhz": summ["cpu_mhz_early"], "sustained_mhz": summ["cpu_mhz_sustained"], "step": step,
          "temp_max_c": temp_max, "decline_after_step_pct": summ["cpu_decline_after_pct"]}
    if step and not hot:
        d = L("The clock went from about %d MHz to about %d MHz (%.0f%% lower) in one step at t=%d s. That is the "
              "Intel turbo window ending: the CPU leaves the short turbo power limit (PL2) for the long-term one (PL1), "
              "as designed. It is a power limit, not heat. Sustained clock: %d MHz. The lever is more watts for PL1 "
              "(HP Performance mode), not cooling." % (step["before_mhz"], step["after_mhz"], step["drop_pct"],
                                                       step["t"], summ["cpu_mhz_sustained"] or step["after_mhz"]),
              "O clock foi de cerca de %d MHz para cerca de %d MHz (%.0f%% menor) de uma vez em t=%d s. Isso é a "
              "janela de turbo da Intel acabando: a CPU sai do limite de potência curto (PL2) para o de longo prazo "
              "(PL1), como projetado. É limite de potência, não calor. Clock sustentado: %d MHz. A alavanca é dar mais "
              "watts ao PL1 (modo Performance da HP), não refrigeração." % (step["before_mhz"], step["after_mhz"],
                                                                          step["drop_pct"], step["t"],
                                                                          summ["cpu_mhz_sustained"] or step["after_mhz"]))
        if decline is not None and decline > 0.08:
            d = {"en": d["en"] + " After the step the clock still fell %.0f%%." % (100 * decline),
                 "pt": d["pt"] + " Depois do degrau o clock ainda caiu %.0f%%." % (100 * decline)}
        if not temp_src:
            d = {"en": d["en"] + no_temp["en"], "pt": d["pt"] + no_temp["pt"]}
        return summ, _stress_f("cpu", "info", "turbo_window",
                               L("CPU: turbo window ended at %d s (power limit, normal)" % step["t"],
                                 "CPU: janela de turbo acabou em %d s (limite de potência, normal)" % step["t"]), d, ev)
    if hot and (step or (decline is not None and decline > 0.08)):
        return summ, _stress_f("cpu", "warn", "thermal",
                               L("CPU: running hot (%.0f C) and losing clock" % temp_max,
                                 "CPU: quente (%.0f C) e perdendo clock" % temp_max),
                               L("The CPU reached %.0f C while its clock fell to %d MHz. That is heat limiting it: "
                                 "check fans, vents and the surface under the laptop." % (temp_max, sustained or 0),
                                 "A CPU chegou a %.0f C enquanto o clock caiu para %d MHz. Isso é calor limitando: "
                                 "confira ventoinhas, saídas de ar e a superfície embaixo do notebook."
                                 % (temp_max, sustained or 0)), ev)
    if decline is not None and decline > 0.10:
        d = L("The clock declined gradually by %.0f%% during the load (no single turbo step)." % (100 * decline),
              "O clock caiu aos poucos %.0f%% durante a carga (sem um degrau único de turbo)." % (100 * decline))
        if temp_src:
            d = {"en": d["en"] + " Temperatures stayed below 95 C, so it looks like a power or firmware limit.",
                 "pt": d["pt"] + " As temperaturas ficaram abaixo de 95 C, então parece limite de potência ou de "
                                 "firmware."}
        else:
            d = {"en": d["en"] + " Without a CPU temperature source VOLT cannot tell heat from a power limit." +
                 no_temp["en"],
                 "pt": d["pt"] + " Sem fonte de temperatura da CPU o VOLT não distingue calor de limite de potência." +
                 no_temp["pt"]}
        return summ, _stress_f("cpu", "info", "decline", L("CPU: gradual clock decline", "CPU: queda gradual de clock"),
                               d, ev)
    return summ, _stress_f("cpu", "pass", "steady",
                           L("CPU: clock held at about %d MHz" % (sustained or 0),
                             "CPU: clock se manteve em cerca de %d MHz" % (sustained or 0)),
                           L("No turbo step or decline was seen during this load.",
                             "Não houve degrau de turbo nem queda durante esta carga."), ev)


def _stress_analyze_gpu(rec, load):
    g = rec.get("gpu") or {}
    lim = rec.get("limits") or {}
    summ = {}
    status = g.get("status")
    if status in ("na", "error", None, "pending", "off"):
        why = g.get("fatal") or ""
        return summ, _stress_f("gpu", "na", "na", L("GPU: not tested", "GPU: não testada"),
                               L("The GPU part did not run. %s" % why, "A parte de GPU não rodou. %s" % why))
    if status == "igpu" or (g.get("has_nvidia") and g.get("renderer") and not g.get("discrete")):
        return summ, _stress_f("gpu", "warn", "igpu", L("GPU: test ran on the integrated GPU", "GPU: o teste rodou na "
                                                                                             "GPU integrada"),
                               L("The page rendered on '%s', not on the NVIDIA card, so there is no GPU verdict."
                                 % (g.get("renderer") or "?")[:90],
                                 "A página renderizou em '%s', não na placa NVIDIA, então não há veredito de GPU."
                                 % (g.get("renderer") or "?")[:90]), {"renderer": g.get("renderer")})
    dur = max([s.get("t") or 0 for s in load] or [0])
    t_min = max(STRESS_GPU_WARM_S, int(dur * 0.3))
    win = [s for s in load if (s.get("t") or 0) >= t_min and _stress_pick(s, "gpu_power_w", "gpu_power") is not None]
    if len(win) < 8:
        return summ, _stress_f("gpu", "info", "no_telemetry", L("GPU: no power telemetry", "GPU: sem telemetria de "
                                                                                          "potência"),
                               L("nvidia-smi gave no power readings, so only the stability checks count for the GPU.",
                                 "O nvidia-smi não deu leituras de potência, então só as checagens de estabilidade "
                                 "contam para a GPU."))
    pw = _stress_vals(win, "gpu_power_w", "gpu_power")
    util = _stress_vals(win, "gpu_util")
    clk = _stress_vals(win, "gpu_clock")
    temp = [v for v in _stress_vals(win, "gpu_temp") if v is not None]
    bits = [stress_reason_bits(_stress_pick(s, "gpu_reasons")) for s in win]
    bits = [b for b in bits if b is not None]
    share = (lambda mask: (sum(1 for b in bits if b & mask) / float(len(bits))) if bits else 0.0)
    p_med = _stress_med(pw)
    p_max = max(v for v in pw if v is not None)
    u_med = _stress_med(util)
    enforced = lim.get("enforced_w") or _stress_med(_stress_vals(win, "gpu_power_limit_w", "gpu_power_limit"))
    default_w = lim.get("default_w")
    max_w = lim.get("max_w")
    ref = enforced or default_w
    cap, therm, hw = share(0x4), share(0x20 | 0x40), share(0x8 | 0x80)
    t_max = max(temp) if temp else None
    summ.update(gpu_power_med=round(p_med, 1), gpu_power_max=round(p_max, 1), gpu_util_med=u_med,
                gpu_clock_med=_stress_med(clk), gpu_temp_max=t_max, gpu_power_cap_pct=round(100 * cap),
                gpu_thermal_pct=round(100 * therm), gpu_hw_slow_pct=round(100 * hw), gpu_enforced_w=enforced,
                gpu_default_w=default_w, gpu_max_w=max_w,
                gpu_pct_of_limit=round(100.0 * p_med / ref) if ref else None, gpu_level_max=g.get("level_max"))
    ev = {"power_median_w": summ["gpu_power_med"], "power_max_w": summ["gpu_power_max"], "limit_w": ref,
          "default_w": default_w, "max_w": max_w, "util_median": u_med, "clock_median_mhz": summ["gpu_clock_med"],
          "temp_max_c": t_max, "power_cap_pct": summ["gpu_power_cap_pct"], "thermal_pct": summ["gpu_thermal_pct"],
          "hw_slowdown_pct": summ["gpu_hw_slow_pct"], "renderer": g.get("renderer")}
    load_txt = L("Load reached: %.0f W median (max %.0f W)%s." % (p_med, p_max,
                                                                 (", %.0f%% of the %.0f W limit" % (100 * p_med / ref, ref))
                                                                 if ref else ""),
                 "Carga atingida: %.0f W de mediana (máx. %.0f W)%s." % (p_med, p_max,
                                                                       (", %.0f%% do limite de %.0f W"
                                                                        % (100 * p_med / ref, ref)) if ref else ""))

    def with_load(d):
        return {"en": d["en"] + " " + load_txt["en"], "pt": d["pt"] + " " + load_txt["pt"]}
    if u_med is not None and u_med < 85:
        return summ, _stress_f("gpu", "info", "light", L("GPU: load too light to judge", "GPU: carga leve demais para "
                                                                                       "avaliar"),
                               with_load(L("GPU utilization stayed at %.0f%%, so this run cannot judge power or clocks."
                                           % u_med,
                                           "A utilização da GPU ficou em %.0f%%, então este teste não avalia potência "
                                           "nem clocks." % u_med)), ev)
    if hw >= 0.05:
        return summ, _stress_f("gpu", "warn", "hw_slowdown", L("GPU: hardware slowdown seen", "GPU: redução de clock "
                                                                                             "por hardware"),
                               with_load(L("The GPU reported hardware slowdown / power brake in %.0f%% of the samples. "
                                           "On a laptop this usually means a weak or wrong charger (use the HP barrel "
                                           "adapter, not USB-C) or the battery path." % (100 * hw),
                                           "A GPU reportou redução por hardware / freio de potência em %.0f%% das "
                                           "amostras. Em notebook isso costuma ser carregador fraco ou errado (use a "
                                           "fonte HP original, não USB-C) ou a bateria." % (100 * hw))), ev)
    if therm >= 0.10 or (t_max is not None and t_max >= 87):
        return summ, _stress_f("gpu", "warn", "thermal", L("GPU: heat limited", "GPU: limitada por calor"),
                               with_load(L("Thermal slowdown in %.0f%% of the samples, max %s C. Check fans and vents."
                                           % (100 * therm, ("%.0f" % t_max) if t_max is not None else "?"),
                                           "Redução por temperatura em %.0f%% das amostras, máx. %s C. Confira "
                                           "ventoinhas e saídas de ar." % (100 * therm, ("%.0f" % t_max)
                                                                           if t_max is not None else "?"))), ev)
    if (default_w and max_w and max_w > default_w + 10 and abs(p_med - default_w) <= 0.08 * default_w
            and cap >= 0.5 and (u_med or 0) >= 90):
        return summ, _stress_f("gpu", "warn", "base_power", L("GPU held at base power (%.0f W of %.0f W possible)"
                                                              % (default_w, max_w),
                                                              "GPU presa na potência base (%.0f W de %.0f W possíveis)"
                                                              % (default_w, max_w)),
                               with_load(L("Under a load that saturates it, the GPU sat on its %.0f W base limit with "
                                           "the power-cap flag set in %.0f%% of the samples. The card can take up to "
                                           "%.0f W when the laptop is in its performance mode (OMEN Gaming Hub is "
                                           "gone). VOLT's 'HP Performance mode' item can raise it (experimental)."
                                           % (default_w, 100 * cap, max_w),
                                           "Sob uma carga que a satura, a GPU ficou no limite base de %.0f W com o "
                                           "indicador de limite de potência ativo em %.0f%% das amostras. A placa "
                                           "aguenta até %.0f W quando o notebook está no modo de desempenho (o OMEN "
                                           "Gaming Hub foi removido). O item 'Modo Performance da HP' do VOLT pode "
                                           "subir isso (experimental)." % (default_w, 100 * cap, max_w))), ev)
    if cap >= 0.5:
        return summ, _stress_f("gpu", "info", "power_limit", L("GPU: ran at its power limit (normal)",
                                                               "GPU: rodou no limite de potência (normal)"),
                               with_load(L("The power-cap flag was set in %.0f%% of the samples; a GPU-bound load is "
                                           "supposed to end there." % (100 * cap),
                                           "O indicador de limite de potência ficou ativo em %.0f%% das amostras; uma "
                                           "carga pesada de GPU deve terminar aí mesmo." % (100 * cap))), ev)
    if ref and p_med < 0.85 * ref:
        return summ, _stress_f("gpu", "info", "light", L("GPU: load did not reach the power limit",
                                                         "GPU: a carga não chegou ao limite de potência"),
                               with_load(L("Power stayed well below the limit with no limit flags, so this run cannot "
                                           "say whether the GPU is held back. The stability checks still count.",
                                           "A potência ficou bem abaixo do limite e sem indicadores de limite, então "
                                           "este teste não diz se a GPU está sendo segurada. As checagens de "
                                           "estabilidade continuam valendo.")), ev)
    return summ, _stress_f("gpu", "pass", "ok", L("GPU: no limits seen", "GPU: sem limites aparentes"),
                           with_load(L("No thermal, hardware or power-cap limits were seen under load.",
                                       "Nenhum limite térmico, de hardware ou de potência apareceu sob carga.")), ev)


def _stress_analyze_stability(rec):
    kind = rec.get("kind")
    dur = int(rec.get("duration") or 0)
    errs = rec.get("errors") or {}
    chk = rec.get("checks") or {}
    g = rec.get("gpu") or {}
    page = g.get("page") or {}
    parts, fails = [], []
    ev = {"duration_s": dur}
    if kind in ("cpu", "combo", "full") and rec.get("cpu_workers"):
        n = int(chk.get("cpu") or 0)
        ev["cpu_checks"], ev["cpu_errors"] = n, int(errs.get("cpu") or 0)
        if n:
            parts.append(L("CPU %d verified %s" % (n, "matrix products" if rec.get("cpu_mode") != "python"
                                                   else "blocks (light check)"),
                           "CPU %d %s conferidos" % (n, "produtos de matrizes" if rec.get("cpu_mode") != "python"
                                                    else "blocos (checagem leve)")))
        if ev["cpu_errors"]:
            fails.append(L("CPU: %d wrong results" % ev["cpu_errors"], "CPU: %d resultados errados" % ev["cpu_errors"]))
    if kind in ("ram", "full") and rec.get("ram_workers"):
        gb = safe_float(chk.get("ram_gb"), 0.0)
        ev["ram_gb_verified"], ev["ram_errors"] = gb, int(errs.get("ram") or 0)
        ev["ram_tested_mb"] = rec.get("ram_tested_mb")
        if gb:
            parts.append(L("RAM %.1f GB tested, %.0f GB written and read back" % ((rec.get("ram_tested_mb") or 0) / 1024.0,
                                                                              gb),
                           "RAM %.1f GB testados, %.0f GB escritos e relidos" % ((rec.get("ram_tested_mb") or 0) / 1024.0,
                                                                              gb)))
        if ev["ram_errors"]:
            fails.append(L("RAM: %d wrong values" % ev["ram_errors"], "RAM: %d valores errados" % ev["ram_errors"]))
    gpu_invalid, gpu_warn = False, None
    if kind in ("gpu", "combo", "full") and page:
        ic, fc = int(page.get("int_checks") or 0), int(page.get("float_checks") or 0)
        ie, fe = int(page.get("int_errors") or 0), int(page.get("float_errors") or 0)
        conf = int(page.get("int_confirmed") or 0) + int(page.get("float_confirmed") or 0)
        ev.update(gpu_int_checks=ic, gpu_float_checks=fc, gpu_errors=ie + fe, gpu_confirmed=conf,
                  gpu_float_reliable=page.get("float_reliable"), gpu_int_mode=page.get("int_mode"),
                  gpu_variant_changes=page.get("variant_changes"), gpu_invalid=bool(page.get("invalid")),
                  gpu_invalid_reason=page.get("invalid_reason"), gpu_mismatches_unfocused=page.get("mismatches_unfocused"),
                  gpu_lost=bool(g.get("lost")), gpu_tdr_events=g.get("tdr_events"))
        if ic + fc:
            parts.append(L("GPU %d exact checks" % (ic + fc), "GPU %d checagens exatas" % (ic + fc)))
        if g.get("tdr_events"):
            fails.append(L("GPU: the display driver reset during the test (Event 4101)",
                           "GPU: o driver de vídeo reiniciou durante o teste (Evento 4101)"))
        elif g.get("lost"):
            gpu_invalid = True
        if page.get("invalid"):
            gpu_invalid = True
        elif conf > 0 or (ie + fe) >= 2:
            fails.append(L("GPU: %d mismatching checks (%d confirmed by a re-render)" % (ie + fe, conf),
                           "GPU: %d checagens divergentes (%d confirmadas ao renderizar de novo)" % (ie + fe, conf)))
        elif ie + fe == 1:
            gpu_warn = L("GPU: one mismatch that did not repeat on the re-render. Run the test again to confirm.",
                         "GPU: uma divergência que não se repetiu ao renderizar de novo. Rode o teste de novo para "
                         "confirmar.")
    joined_en = ", ".join(p["en"] for p in parts) or "nothing verified"
    joined_pt = ", ".join(p["pt"] for p in parts) or "nada conferido"
    if fails:
        return _stress_f("stability", "fail", "fail", L("Errors found under load", "Erros encontrados sob carga"),
                         L("; ".join(f["en"] for f in fails) + ". Verified: %s. Undo any overclock/undervolt and run "
                           "again." % joined_en,
                           "; ".join(f["pt"] for f in fails) + ". Conferido: %s. Desfaça qualquer overclock/undervolt "
                           "e rode de novo." % joined_pt), ev)
    if gpu_invalid:
        reason = page.get("invalid_reason") or ("context_lost" if g.get("lost") else "")
        why = {"hidden": L("the GPU window was minimized or hidden", "a janela de GPU foi minimizada ou escondida"),
               "mismatch_unfocused": L("a check mismatched while the GPU window was not in front",
                                       "uma checagem divergiu com a janela de GPU fora da frente"),
               "context_lost": L("the page lost its GPU context (no driver reset event was found)",
                                 "a página perdeu o contexto de GPU (sem evento de reset do driver)")}.get(
            reason, L("the GPU window lost visibility or focus", "a janela de GPU perdeu visibilidade ou foco"))
        return _stress_f("stability", "invalid", "invalid", L("GPU check invalid: repeat with the window in front",
                                                              "Checagem de GPU inválida: repita com a janela na frente"),
                         L("No GPU verdict because %s. That is counted as an invalid run, not as errors. Other parts: "
                           "%s." % (why["en"], joined_en),
                           "Sem veredito de GPU porque %s. Isso conta como teste inválido, não como erro. Demais "
                           "partes: %s." % (why["pt"], joined_pt)), ev)
    if not parts:
        return _stress_f("stability", "na", "na", L("Stability: nothing verified", "Estabilidade: nada conferido"),
                         L("No verified checks ran, so there is no stability result.",
                           "Nenhuma checagem conferida rodou, então não há resultado de estabilidade."), ev)
    if gpu_warn:
        return _stress_f("stability", "warn", "unconfirmed", L("One unconfirmed GPU mismatch", "Uma divergência de GPU "
                                                                                             "não confirmada"),
                         {"en": gpu_warn["en"] + " Verified: %s." % joined_en,
                          "pt": gpu_warn["pt"] + " Conferido: %s." % joined_pt}, ev)
    if dur >= STRESS_LONG_S:
        return _stress_f("stability", "pass", "pass", L("No errors in %d min" % (dur // 60), "Nenhum erro em %d min"
                                                        % (dur // 60)),
                         L("Every result was verified: %s." % joined_en, "Todos os resultados foram conferidos: %s."
                           % joined_pt), ev)
    return _stress_f("stability", "pass", "pass_quick", L("No errors in %d s (quick check)" % dur,
                                                          "Nenhum erro em %d s (checagem rápida)" % dur),
                     L("Every result was verified: %s. A short run only shows the PC is not grossly unstable; a "
                       "stability claim needs 15 to 30 minutes." % joined_en,
                       "Todos os resultados foram conferidos: %s. Um teste curto só mostra que o PC não está muito "
                       "instável; para afirmar estabilidade são necessários 15 a 30 minutos." % joined_pt), ev)


def stress_analyze(rec):
    """Fill rec["summary"], rec["findings"] (ordered: stability, cpu, gpu, ram) and rec["verdicts"] (codes)."""
    samples = rec.get("samples") or []
    load = [s for s in samples if s.get("phase") == "load"]
    kind = rec.get("kind")
    summary = {"n_load": len(load), "duration_s": rec.get("duration")}
    findings = [_stress_analyze_stability(rec)]
    if kind in ("cpu", "combo", "full"):
        cs, cf = _stress_analyze_cpu(rec, load)
        summary.update(cs)
        findings.append(cf)
    if kind in ("gpu", "combo", "full"):
        gs, gf = _stress_analyze_gpu(rec, load)
        summary.update(gs)
        findings.append(gf)
    if kind in ("ram", "full"):
        rb = _stress_vals(load, "ram_gbs")
        summary["ram_gbs_med"] = _stress_med(rb)
        mb = rec.get("ram_tested_mb") or 0
        errs = int((rec.get("errors") or {}).get("ram") or 0)
        txt = L("%.1f GB tested (of %s GB free at start), %d passes, %d wrong values. This is a sanity check: it does not "
                "replace MemTest86 or TestMem5 when tuning memory." % (mb / 1024.0, ((rec.get("ram_plan") or {})
                                                                                   .get("avail_mb", 0) // 1024) or "?",
                                                                       rec.get("ram_passes") or 0, errs),
                "%.1f GB testados (de %s GB livres no início), %d passadas, %d valores errados. É uma checagem de "
                "sanidade: não substitui MemTest86 ou TestMem5 para ajuste de memória." % (
                    mb / 1024.0, ((rec.get("ram_plan") or {}).get("avail_mb", 0) // 1024) or "?",
                    rec.get("ram_passes") or 0, errs))
        findings.append(_stress_f("ram", "fail" if errs else ("pass" if mb else "na"), "ram_fail" if errs else
                                  ("ram_ok" if mb else "na"),
                                  L("RAM sanity check: %s" % ("errors" if errs else "no errors"),
                                    "Checagem de RAM: %s" % ("com erros" if errs else "sem erros")), txt,
                                  {"tested_mb": mb, "passes": rec.get("ram_passes"), "errors": errs,
                                   "gbs_median": summary["ram_gbs_med"]}))
    rec["summary"] = summary
    rec["findings"] = findings
    rec["verdicts"] = {f["part"]: f["code"] for f in findings}
    rec["status"] = findings[0]["status"]
    return rec


def _stress_note_health(rec):
    """Hand sustained-load facts to 40_health (PWR/GPU checks). Real runs only."""
    if rec.get("demo") or DEMO:
        return
    s = rec.get("summary") or {}
    try:
        if s.get("cpu_mhz_early") and s.get("cpu_mhz_sustained"):
            health_note_load("cpu", {"early_mhz": s["cpu_mhz_early"], "late_mhz": s["cpu_mhz_sustained"],
                                     "step_s": (s.get("cpu_step") or {}).get("t"), "seconds": rec.get("duration"),
                                     "source": "VOLT stress %s" % rec.get("kind"), "limit_pct_avg": None})
        if s.get("gpu_power_med") is not None and (rec.get("gpu") or {}).get("discrete"):
            health_note_load("gpu", {"power_avg": s["gpu_power_med"], "power_max": s.get("gpu_power_max"),
                                     "util_avg": s.get("gpu_util_med"), "temp_max": s.get("gpu_temp_max"),
                                     "reasons_pct": {"sw_power_cap": s.get("gpu_power_cap_pct"),
                                                     "sw_thermal": s.get("gpu_thermal_pct"),
                                                     "hw_slowdown": s.get("gpu_hw_slow_pct")},
                                     "enforced_w": s.get("gpu_enforced_w"), "default_w": s.get("gpu_default_w"),
                                     "renderer": rec["gpu"].get("renderer"), "seconds": rec.get("duration"),
                                     "source": "VOLT stress %s (WebGL2)" % rec.get("kind")})
    except Exception as e:
        _stress_warn_once("health_note_load", "stress: health_note_load failed: %r" % e)


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def _stress_hist_path():
    return os.path.join(PATHS["stress"], "history_demo.json" if DEMO else "history.json")


def _stress_downsample(samples, cap=STRESS_MAX_SAMPLES):
    if len(samples) <= cap:
        return samples
    idle = [s for s in samples if s.get("phase") == "idle"]
    rest = [s for s in samples if s.get("phase") != "idle"]
    step = int(math.ceil(len(rest) / float(max(1, cap - len(idle)))))
    return idle + rest[::step]


def stress_save(rec):
    with _STRESS_LOCK:
        items = read_json(_stress_hist_path(), [])
        items = items if isinstance(items, list) else []
        r = dict(rec)
        r["samples"] = _stress_downsample(list(rec.get("samples") or []))
        items.append(r)
        write_json(_stress_hist_path(), items[-STRESS_HISTORY_MAX:])
    return rec


def _stress_load_all():
    items = read_json(_stress_hist_path(), [])
    items = items if isinstance(items, list) else []
    if not items and DEMO:
        items = _stress_demo_seed()
    return items


def _stress_brief(r):
    return {k: v for k, v in r.items() if k != "samples"}


def stress_history(limit=STRESS_HISTORY_MAX):
    """Newest first, without samples."""
    return [_stress_brief(r) for r in reversed(_stress_load_all()[-limit:])]


def stress_latest(full=True):
    items = _stress_load_all()
    if not items:
        return None
    return items[-1] if full else _stress_brief(items[-1])


def stress_get(rec_id):
    for r in _stress_load_all():
        if r.get("id") == rec_id:
            return r
    return None


def stress_report_digest(limit=5):
    """Compact list for the report bundle / RESUMO_PARA_CLAUDE.md."""
    out = []
    for r in stress_history(limit):
        out.append({"when": r.get("when"), "kind": r.get("kind"), "seconds": r.get("duration"), "demo": r.get("demo"),
                    "status": r.get("status"), "verdicts": r.get("verdicts"), "summary": r.get("summary"),
                    "findings": [{"part": f["part"], "status": f["status"], "code": f["code"], "title": f["title"]["en"]}
                                 for f in r.get("findings") or []],
                    "gpu_renderer": (r.get("gpu") or {}).get("renderer"), "notes": [n.get("en") for n in r.get("notes") or []]})
    return out


def stress_live():
    with _STRESS_LOCK:
        live = dict(_STRESS_LIVE)
    return live if live.get("job") else None


# ---------------------------------------------------------------------------
# Demo (his i7-13620H + RTX 4060 Laptop, mirroring fixtures/stress.json without the v2 false positives)
# ---------------------------------------------------------------------------

def _stress_demo_record(kind, seconds, seed=11, when=None):
    rnd = random.Random(seed)
    want_cpu, want_ram, want_gpu = kind in ("cpu", "combo", "full"), kind in ("ram", "full"), kind in ("gpu", "combo",
                                                                                                       "full")
    rec = {"id": "s%s_demo%d" % ((when or now_iso()).replace("-", "").replace(":", "").replace("T", "_")[:15], seed),
           "version": APP_VERSION, "kind": kind, "seconds": seconds, "duration": seconds, "when": when or now_iso(),
           "demo": True, "dry": True, "stopped": False, "low_priority": True, "numpy": True,
           "cpu_mode": "numpy" if want_cpu else None, "cpu_exact": True if want_cpu else None,
           "cpu_workers": (16 - (1 if want_gpu else 0) - (2 if want_ram else 0)) if want_cpu else 0,
           "ram_workers": 4 if want_ram else 0, "ram_mb": 24576 if want_ram else 0,
           "ram_tested_mb": 24576.0 if want_ram else 0, "ram_passes": 0, "threads_mode": False,
           "ram_plan": {"mb": 24576, "ceiling_mb": 24576, "avail_mb": 35100, "total_mb": 40652} if want_ram else None,
           "hw": {"cpu": "13th Gen Intel(R) Core(TM) i7-13620H", "threads": 16,
                  "gpu": "NVIDIA GeForce RTX 4060 Laptop GPU", "ram_gb": 39.7},
           "limits": {"enforced_w": 80.0, "default_w": 80.0, "max_w": 120.0} if want_gpu else {},
           "samples": [], "per_worker": [], "errors": {"cpu": 0, "ram": 0, "gpu": 0}, "checks": {"cpu": 0, "ram_gb": 0.0},
           "gpu": {"status": "off"}, "notes": [], "worker_errors": [], "workers_seen": 0}
    for k in range(5):
        rec["samples"].append({"phase": "idle", "t": k - 5, "cpu_util": round(rnd.uniform(3, 9), 1),
                               "cpu_eff_mhz": int(rnd.uniform(1450, 1600)), "gpu_util": float(rnd.choice([0, 0, 2, 5])),
                               "gpu_clock": 210.0, "gpu_mem_clock": 405.0, "gpu_temp": round(rnd.uniform(47, 51)),
                               "gpu_power_w": round(rnd.uniform(1.6, 2.6), 2), "gpu_power_limit_w": 80.0 if want_gpu else None,
                               "gpu_reasons": 0x1, "ram_used_gb": 14.2})
    step_t = 52 if kind == "cpu" else 45
    plateau = 3450 if kind == "cpu" else (3380 if kind == "combo" else 3520)
    sustained = 2470 if kind == "cpu" else (2430 if kind == "combo" else 2470)
    g_hi = {"cpu": 104.0, "combo": 99.0, "full": 86.0}.get(kind, 0)
    g_lo = {"cpu": 86.0, "combo": 81.0, "full": 66.0}.get(kind, 0)
    level, last_change, level_max = 3, 0, 3
    cpu_products = 0
    ram_bytes = 0.0
    per = 2.0 * 384 ** 3
    for t in range(1, seconds + 1):
        s = {"t": t, "phase": "load" if t > 5 else "ramp", "ram_used_gb": 14.6 + (24.0 if want_ram else 0.4)}
        if want_cpu:
            mhz = (plateau if t < step_t else sustained) + rnd.uniform(-35, 35)
            gf = (g_hi if t < step_t else g_lo) + rnd.uniform(-1.5, 1.5)
            s.update(cpu_util=100.0, cpu_eff_mhz=int(mhz), gflops=round(gf, 2))
            cpu_products += int(gf * 1e9 / per)
        else:
            s.update(cpu_util=round(rnd.uniform(8, 16), 1), cpu_eff_mhz=int(rnd.uniform(2600, 3300)))
        if want_ram:
            gbs = (9.6 if want_cpu else 12.8) + rnd.uniform(-0.5, 0.5)
            s["ram_gbs"] = round(gbs, 2)
            ram_bytes += gbs * 1e9
        if want_gpu:
            if t > 6 and t - last_change >= 3 and min(79.7, 50.0 + 7.5 * level) < 74.4:
                level += 1
                last_change = t
                level_max = max(level_max, level)
            p_target = min(79.7, 50.0 + 7.5 * level)
            pw = p_target + rnd.uniform(-0.7, 0.4)
            capped = p_target >= 79 and rnd.random() < 0.88
            temp = 77.0 - 22.0 * math.exp(-t / 55.0) + rnd.uniform(-0.6, 0.6)
            s.update(gpu_util=float(rnd.choice([98, 99, 99, 100])), gpu_power_w=round(pw, 2), gpu_power_limit_w=80.0,
                     gpu_clock=float(int(2330 - 0.25 * min(t, 160) + rnd.uniform(-20, 20))), gpu_mem_clock=8001.0,
                     gpu_temp=round(temp), gpu_reasons=0x4 if capped else 0x0, gpu_level=level,
                     gpu_fps=round(94 - 6 * (level - 4) + rnd.uniform(-2, 2), 1) if level >= 4 else
                     round(120 + rnd.uniform(-3, 3), 1),
                     gpu_ft_p50=round(10.6 + rnd.uniform(-0.3, 0.3), 2), gpu_ft_p99=round(12.9 + rnd.uniform(-0.5, 0.8), 2),
                     gpu_checks=max(0, (t - 5) // 2) * 2, gpu_errors=0)
        s["errors"] = 0
        rec["samples"].append(s)
    rec["checks"]["cpu"] = cpu_products
    rec["checks"]["ram_gb"] = round(ram_bytes / 1e9, 1)
    rec["ram_passes"] = int(ram_bytes / (24576 * 1048576 * 2.5)) if want_ram else 0
    if want_cpu:
        rec["workers_seen"] = rec["cpu_workers"]
        rec["per_worker"] = [{"wid": w, "gflops": round((7.4 if w < 12 else 4.1) + rnd.uniform(-0.2, 0.2), 2)}
                             for w in range(rec["cpu_workers"])]
    if want_gpu:
        n_chk = max(0, (seconds - 5) // 2)
        rec["gpu"] = {"status": "done", "run": "demo", "attempts": 1, "has_nvidia": True, "discrete": True,
                      "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)",
                      "vendor": "Google Inc. (NVIDIA)", "level_max": level_max, "lost": False, "invalid": False,
                      "invalid_reason": "", "final_received": True,
                      "page": {"t": float(seconds), "frames": int(seconds * 96), "fps": 95.2, "ft_p50": 10.6,
                               "ft_p95": 11.8, "ft_p99": 12.9, "ft_max": 31.0, "gpu_ms_p50": 9.8, "level": level,
                               "level_max": level_max, "passes": 2, "burn": 256 * level, "width": 1264, "height": 721,
                               "warm": True, "int_mode": "golden", "int_golden_ok": True, "int_checks": n_chk,
                               "int_errors": 0, "int_confirmed": 0, "float_reliable": True, "float_checks": n_chk,
                               "float_errors": 0, "float_confirmed": 0, "variant_changes": 0,
                               "mismatches_unfocused": 0, "invalid": False, "lost": False, "hidden_s": 0.0,
                               "unfocused_s": 0.0, "final": True, "reason": "backend",
                               "events": [{"t": 0.3, "type": "focus"}], "timer_query": True,
                               "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU Direct3D11 vs_5_0 ps_5_0, "
                                           "D3D11)"}}
    elif kind in ("cpu", "ram"):
        rec["gpu"] = {"status": "off"}
    rec["title"] = L("Stress test %s (%d s)" % (kind.upper(), seconds),
                     "Teste de estresse %s (%d s)" % (kind.upper(), seconds))
    return stress_analyze(rec)


def _stress_demo_seed():
    return [_stress_demo_record("combo", 60, seed=11, when="2026-09-30T18:36:00"),
            _stress_demo_record("full", 180, seed=12, when="2026-09-30T18:42:00")]


def _stress_demo_run(job, kind, seconds, opts):
    """Simulated run: same record shape, live events and progress, a few seconds of wall time, honours cancel."""
    rec = _stress_demo_record(kind, seconds, seed=random.randint(1, 10 ** 6))
    load = [s for s in rec["samples"] if s.get("phase") != "idle"]
    pause = min(0.02, 4.0 / max(1, len(load)))
    _stress_live_set(job=(job or {}).get("id"), kind=kind, t=0, seconds=seconds, sample=None, started=now_iso())
    done = 0
    try:
        for s in load:
            if job_cancelled(job):
                break
            done = s["t"]
            _stress_live_set(t=done, sample=s)
            emit("stress", {"job": (job or {}).get("id"), "kind": kind, "seconds": seconds, "sample": s, "demo": True})
            job_progress(job, int(100 * done / float(seconds)) - 1,
                         L("%s load (demo), %d s left" % (kind.upper(), seconds - done),
                           "Carga %s (demonstração), faltam %d s" % (kind.upper(), seconds - done)))
            time.sleep(pause)
    finally:
        _stress_live_set(job=None, kind=None, t=None, sample=None)
    if done < seconds:
        rec["samples"] = [s for s in rec["samples"] if s.get("phase") == "idle" or s["t"] <= done]
        rec["duration"] = done
        rec["stopped"] = True
        stress_analyze(rec)
    rec["id"] = "s%s" % ts_compact()
    rec["when"] = now_iso()
    return rec


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@route("POST", "/api/stress")
def stress_api_start(req):
    body = req.body if isinstance(req.body, dict) else {}
    kind = str(body.get("kind") or "combo").lower()
    if kind not in STRESS_KINDS:
        raise ApiError(400, L("Unknown stress test kind: %s" % kind, "Tipo de teste de estresse desconhecido: %s" % kind))
    seconds = safe_int(body.get("seconds"), 120) or 120
    opts = {}
    if "low_priority" in body:
        opts["low_priority"] = bool(body.get("low_priority"))
    if body.get("gpu_load") is not None:
        gl = str(body.get("gpu_load")).lower()
        opts["gpu_load"] = "auto" if gl == "auto" else int(clamp(safe_int(gl, 3) or 3, 1, STRESS_GPU_MAX_LEVEL))
    if body.get("ram_mb") is not None:
        opts["ram_mb"] = safe_int(body.get("ram_mb"))
    title = L("Stress test %s (%d s)" % (kind.upper(), seconds), "Teste de estresse %s (%d s)" % (kind.upper(), seconds))
    return job_submit("stress", title, stress_run, kind, seconds, opts)


@route("POST", "/api/stress/gpu/report")
def stress_api_gpu_report(req):
    return stress_gpu_report(req.body if isinstance(req.body, dict) else None)


@route("GET", "/api/stress/history")
def stress_api_history(req):
    q = getattr(req, "query", None) or {}
    rid = q.get("id")
    if rid:
        r = stress_get(rid)
        if r is None:
            raise ApiError(404, L("Stress record not found", "Registro de teste não encontrado"))
        return r
    return {"items": stress_history(), "latest": stress_latest(full=True), "running": stress_live(),
            "temporary_pending": len(stress_temp_pending()), "numpy": bool(HAVE_NUMPY), "kinds": list(STRESS_KINDS)}


def stress_monitor():
    """One telemetry sample for the live Monitor page, plus the running stress test (if any)."""
    out = {}
    try:
        out = dict(sensors_sample() or {})
    except Exception as e:
        out = {"error": L("Sensors unavailable: %s" % e, "Sensores indisponíveis: %s" % e)}
    bits = stress_reason_bits(_stress_pick(out, "gpu_reasons_mask", "gpu_reasons_bits", "gpu_reasons"))
    out["gpu_reasons_bits"] = bits
    out["gpu_reasons_names"] = stress_reason_names(bits)
    out["stress"] = stress_live()
    return out


@route("GET", "/api/monitor")
def stress_api_monitor(req):
    return stress_monitor()


