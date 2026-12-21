# ===========================================================================
# MODULE 20_sensors.py
# ===========================================================================
# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# 20_sensors: live telemetry.
#  - GPU: ONE nvidia-smi process in loop mode (-lms) read by a thread; never a process per sample. If the loop
#    output stays silent (block-buffered pipe on some drivers) it is stopped and replaced by polling (>= 1 s).
#  - CPU utilization without PDH: GetSystemTimes deltas (or psutil). Effective clock from LibreHardwareMonitor
#    when its web server runs, else from 15_probes' pdh_sample when that module provides it.
#  - LibreHardwareMonitor: http://127.0.0.1:8085/data.json (timeout 0.5 s, back-off when absent).
#  - sensors_sample() always returns at once: a background worker does the slow parts. Without sensors_start()
#    the worker stops by itself 15 s after the last sensors_sample() call, so the dGPU can sleep again.
# ---------------------------------------------------------------------------

LHM_URL = "http://127.0.0.1:8085/data.json"
_SN_IDLE_STOP_S = 15.0
_SN_LOCK = threading.RLock()
_SN = {"thread": None, "stop": None, "explicit": False, "interval": 1.0, "last_call": 0.0, "latest": None,
       "series": collections.deque(maxlen=7200), "nv": None, "nv_retry_t": 0.0, "lhm": None, "lhm_t": 0.0,
       "lhm_next": 0.0, "cpu_prev": None, "eff": None, "eff_t": 0.0, "eff_thread": None, "eff_dead": False,
       "started": None, "base_mhz": None}
_SN_T0 = time.time()
_SN_GPU_FIELDS = ["index", "temperature.gpu", "utilization.gpu", "clocks.gr", "clocks.mem", "power.draw",
                  "enforced.power.limit", "power.limit", "pstate", "clocks_event_reasons.active",
                  "clocks_throttle_reasons.active", "memory.used"]


# ---------------------------------------------------------------------------
# GPU stream
# ---------------------------------------------------------------------------

class _SnNvStream(object):
    """nvidia-smi --query-gpu=... -lms N kept alive; the reader thread keeps the latest row of GPU index 0."""

    def __init__(self, path, fields, interval_ms):
        self.path = path
        self.fields = list(fields)
        self.interval_ms = max(100, int(interval_ms))
        self.proc = None
        self.mode = "off"
        self.last = {}
        self.last_t = 0.0
        self.lines = 0
        self.stop_ev = threading.Event()

    def start(self):
        if _PL_FAKE:
            self.mode = "demo"
            return self
        cmd = [self.path, "--query-gpu=" + ",".join(self.fields), "--format=csv,noheader,nounits",
               "-lms", str(self.interval_ms)]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW if IS_WIN else 0,
                                         universal_newlines=True, encoding="utf-8", errors="replace", bufsize=1)
            self.mode = "stream"
            threading.Thread(target=self._reader, name="volt-nvsmi-read", daemon=True).start()
        except (OSError, ValueError) as e:
            log("nvidia-smi stream could not start: %s" % e, level="warn")
            self.proc = None
            self.mode = "poll"
        threading.Thread(target=self._watchdog, name="volt-nvsmi-watch", daemon=True).start()
        return self

    def _take(self, text):
        rows = nvsmi_parse_csv(text, self.fields)
        for r in rows:
            if r.get("index") in (None, 0):
                self.last = r
                self.last_t = time.time()
                self.lines += 1
                return True
        return False

    def _reader(self):
        proc = self.proc
        try:
            for line in proc.stdout:
                if self.stop_ev.is_set():
                    break
                self._take(line)
        except Exception:
            if not self.stop_ev.is_set():
                log_exc("nvidia-smi stream reader")

    def _watchdog(self):
        if self.mode == "stream" and (self.stop_ev.wait(4.0) or self.lines):
            return
        if self.mode == "stream":
            log("nvidia-smi loop output silent after 4 s, polling instead", level="warn")
            self._kill()  # late buffered bursts must not overwrite fresh polled values
        self.mode = "poll"
        cmd = [self.path, "--query-gpu=" + ",".join(self.fields), "--format=csv,noheader,nounits"]
        while not self.stop_ev.is_set():
            rc, out, _err = run(cmd, timeout=5, quiet=True)
            if rc == 0:
                self._take(out)
            self.stop_ev.wait(max(1.0, self.interval_ms / 1000.0))

    def _kill(self):
        p = self.proc
        self.proc = None
        if p is None:
            return
        try:
            p.terminate()
            p.wait(2)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

    def alive(self):
        if self.mode == "demo":
            return True
        if self.mode == "stream":
            return self.proc is not None and self.proc.poll() is None
        return not self.stop_ev.is_set()

    def read(self):
        if self.mode == "demo":
            return _pl_demo_nv_row(self.fields)
        if self.last and time.time() - self.last_t < max(5.0, 4 * self.interval_ms / 1000.0):
            return dict(self.last)
        return {}

    def stop(self):
        self.stop_ev.set()
        self._kill()
        self.mode = "off"


def _sn_ensure_gpu():
    with _SN_LOCK:
        nv = _SN["nv"]
        if nv is not None and nv.alive():
            return nv
        if time.time() < _SN["nv_retry_t"]:
            return nv
        _SN["nv_retry_t"] = time.time() + 15.0
        if nv is not None:
            nv.stop()
            _SN["nv"] = None
    path = nvsmi_path()
    if not path:
        return None
    fields = nvsmi_filter_fields(_SN_GPU_FIELDS)
    if not fields:
        return None
    if "index" not in fields:
        fields = ["index"] + fields if not _PL_FAKE else fields
    with _SN_LOCK:
        iv = _SN["interval"]
    nv = _SnNvStream(path, fields, int(iv * 1000)).start()
    with _SN_LOCK:
        _SN["nv"] = nv
    return nv


# ---------------------------------------------------------------------------
# CPU utilization (no PDH) and effective clock
# ---------------------------------------------------------------------------

def _sn_cpu_times():
    """(idle, total) in 100 ns ticks from GetSystemTimes, or None."""
    try:
        idle, kern, user = W_QWORD(), W_QWORD(), W_QWORD()
        if _pl_fn("kernel32", "GetSystemTimes", W_BOOL, [ctypes.c_void_p] * 3)(
                ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            return int(idle.value), int(kern.value + user.value)  # kernel time includes idle
    except Exception:
        pass
    return None


def _sn_cpu_util(quick=False):
    """CPU % since the previous call (whole machine). quick=True takes a 50 ms sample when there is no previous."""
    if DEMO:
        t = time.time() - _SN_T0
        return round(18 + 14 * abs(math.sin(t / 3.0)) + 3 * abs(math.sin(t * 1.7)), 1), "demo"
    if HAVE_PSUTIL and not IS_WIN:
        try:
            return float(psutil.cpu_percent(interval=0.05 if quick else None)), "psutil"
        except Exception:
            return None, None
    if not IS_WIN:
        return None, None
    cur = _sn_cpu_times()
    if cur is None:
        if HAVE_PSUTIL:
            try:
                return float(psutil.cpu_percent(interval=0.05 if quick else None)), "psutil"
            except Exception:
                pass
        return None, None
    with _SN_LOCK:
        prev = _SN["cpu_prev"]
        _SN["cpu_prev"] = cur
    if prev is None and quick:
        time.sleep(0.05)
        prev, cur = cur, _sn_cpu_times() or cur
        with _SN_LOCK:
            _SN["cpu_prev"] = cur
    if prev is None:
        return None, "GetSystemTimes"
    d_idle, d_tot = cur[0] - prev[0], cur[1] - prev[1]
    if d_tot <= 0:
        return None, "GetSystemTimes"
    return round(clamp(100.0 * (1.0 - d_idle / float(d_tot)), 0.0, 100.0), 1), "GetSystemTimes"


def _sn_base_mhz():
    with _SN_LOCK:
        if _SN["base_mhz"]:
            return _SN["base_mhz"]
    v = safe_int(reg_read("HKLM", r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "~MHz")[1])
    with _SN_LOCK:
        _SN["base_mhz"] = v
    return v


def _sn_eff_loop(stop_ev):
    """Effective clock = % Processor Performance x base MHz, through 15_probes' pdh_sample when it exists."""
    fn = globals().get("pdh_sample")
    path = "\\Processor Information(_Total)\\% Processor Performance"
    base = _sn_base_mhz()
    if fn is None or not base:
        with _SN_LOCK:
            _SN["eff_dead"] = True
        return
    while not stop_ev.is_set():
        try:
            res = fn([path], 1.0) or {}
            vals = [v for v in (res.get(path) or (list(res.values())[0] if res else [])) if v is not None]
            if not vals:
                raise ValueError("no samples")
            with _SN_LOCK:
                _SN["eff"] = round(base * (sum(vals) / len(vals)) / 100.0)
                _SN["eff_t"] = time.time()
        except Exception as e:
            log("sensors: effective clock via PDH unavailable (%s)" % e, level="debug")
            with _SN_LOCK:
                _SN["eff_dead"] = True
            return


def _sn_ensure_eff(stop_ev):
    if DEMO or not IS_WIN:
        return
    with _SN_LOCK:
        if _SN["eff_dead"] or (_SN["eff_thread"] is not None and _SN["eff_thread"].is_alive()):
            return
        t = threading.Thread(target=_sn_eff_loop, args=(stop_ev,), name="volt-sensors-eff", daemon=True)
        _SN["eff_thread"] = t
    t.start()


# ---------------------------------------------------------------------------
# LibreHardwareMonitor web server
# ---------------------------------------------------------------------------

def _sn_lhm_num(text):
    m = re.match(r"^\s*(-?[\d.,]+)\s*(.*)$", str(text or ""))
    if not m:
        return None, ""
    return safe_float(m.group(1)), m.group(2).strip()


def lhm_parse(tree):
    """Flatten LibreHardwareMonitor's data.json tree. Returns {ok, cpu_temp_c, cpu_package_w, cpu_clock_mhz,
    gpu_temp_c, gpu_hotspot_c, sensors:[{path, name, value, unit, kind, hw, id}]}. Decimal commas accepted."""
    sensors = []

    def walk(node, path, hw, group):
        text = str(node.get("Text") or "")
        img = str(node.get("ImageURL") or "").lower()
        kids = node.get("Children") or []
        if "images_icon" in img:  # hardware nodes carry an icon (cpu.png, nvidia.png, ram.png, ...)
            base = img.rsplit("/", 1)[-1]
            for tag in ("cpu", "nvidia", "ati", "amd", "intel", "ram", "hdd", "nic", "mainboard", "chip"):
                if tag in base:
                    hw = tag
                    break
        val = node.get("Value")
        if not kids and val not in (None, "", "-"):
            num, unit = _sn_lhm_num(val)
            sid = str(node.get("SensorId") or "")
            kind = str(node.get("Type") or "").lower() or None
            if not kind:
                low = (group or "").lower()
                for k in ("temperature", "clock", "load", "power", "voltage", "fan", "data", "throughput"):
                    if k in low:
                        kind = k
                        break
            if not kind and unit:
                kind = {"\u00b0c": "temperature", "mhz": "clock", "%": "load", "w": "power", "v": "voltage",
                        "rpm": "fan"}.get(unit.lower())
            if num is not None and len(sensors) < 600:
                sensors.append({"path": " / ".join(path + [text]), "name": text, "value": num, "unit": unit,
                                "kind": kind, "hw": hw, "id": sid or None})
            return
        for ch in kids:
            if isinstance(ch, dict):
                walk(ch, path + [text] if text else path, hw, text)

    if isinstance(tree, dict):
        walk(tree, [], None, None)
    is_cpu = [s for s in sensors if s["hw"] == "cpu" or (s["id"] or "").startswith(("/intelcpu", "/amdcpu"))]
    is_gpu = [s for s in sensors if s["hw"] in ("nvidia", "ati") or (s["id"] or "").startswith("/gpu")]

    def pick(rows, kind, names):
        cand = [s for s in rows if s["kind"] == kind]
        for n in names:
            for s in cand:
                if s["name"].lower() == n.lower():
                    return s["value"]
        return None
    cpu_temp = pick(is_cpu, "temperature", ("CPU Package", "Core (Tctl/Tdie)", "Core Max", "Core Average"))
    if cpu_temp is None:
        temps = [s["value"] for s in is_cpu if s["kind"] == "temperature"]
        cpu_temp = max(temps) if temps else None
    clocks = [s["value"] for s in is_cpu if s["kind"] == "clock" and re.match(r"(?i)^(p-)?core #\d+$", s["name"])]
    return {"ok": True, "cpu_temp_c": cpu_temp,
            "cpu_package_w": pick(is_cpu, "power", ("CPU Package", "Package")),
            "cpu_clock_mhz": round(sum(clocks) / len(clocks)) if clocks else None,
            "gpu_temp_c": pick(is_gpu, "temperature", ("GPU Core",)),
            "gpu_hotspot_c": pick(is_gpu, "temperature", ("GPU Hot Spot",)), "sensors": sensors}


def lhm_read(url=None, timeout=0.5):
    """Read LibreHardwareMonitor's web server (Options > Remote Web Server, port 8085) if it runs. None otherwise.
    Never goes through a proxy. Cached 1 s; after a failure it is not retried for 10 s."""
    now = time.time()
    with _SN_LOCK:
        if _SN["lhm"] is not None and now - _SN["lhm_t"] < 1.0:
            return copy.deepcopy(_SN["lhm"])
        if now < _SN["lhm_next"]:
            return None
    if DEMO:
        return None  # not installed on his laptop: the demo shows the honest "no CPU temperature" state
    import urllib.request
    target = url or LHM_URL
    if not re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?/", target):
        return None
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(target, timeout=timeout) as r:
            raw = r.read(8 * 1024 * 1024)
        data = lhm_parse(json.loads(raw.decode("utf-8-sig", "replace")))
        data["source"] = target
        with _SN_LOCK:
            _SN["lhm"], _SN["lhm_t"] = data, time.time()
        return copy.deepcopy(data)
    except Exception:
        with _SN_LOCK:
            _SN["lhm"] = None
            _SN["lhm_next"] = time.time() + 10.0
        return None


# ---------------------------------------------------------------------------
# Sampling worker
# ---------------------------------------------------------------------------

def _sn_collect(quick=False):
    cpu, cpu_src = _sn_cpu_util(quick=quick)
    mem = plat_memory_status()
    with _SN_LOCK:
        nv = _SN["nv"]
        lhm = _SN["lhm"] if (_SN["lhm"] is not None and time.time() - _SN["lhm_t"] < 10) else None
        eff = _SN["eff"] if time.time() - _SN["eff_t"] < 5 else None
    g = nv.read() if nv is not None else {}
    if DEMO:
        t = time.time() - _SN_T0
        eff = round(2100 + 1300 * abs(math.sin(t / 5.0)))
    elif lhm and lhm.get("cpu_clock_mhz"):
        eff = lhm["cpu_clock_mhz"]
    mask = g.get("clocks_event_reasons.active")
    if mask is None:
        mask = g.get("clocks_throttle_reasons.active")
    try:
        mask_i = (int(mask, 16) if isinstance(mask, str) else int(mask)) if mask is not None else None
    except (TypeError, ValueError):
        mask_i = None
    limit = g.get("enforced.power.limit")
    if limit is None:
        limit = g.get("power.limit")
    return {"t": round(time.time(), 3), "cpu_util": cpu, "cpu_eff_mhz": eff,
            "cpu_temp": lhm.get("cpu_temp_c") if lhm else None,
            "cpu_power_w": lhm.get("cpu_package_w") if lhm else None,
            "gpu_util": g.get("utilization.gpu"), "gpu_clock": g.get("clocks.gr"), "gpu_mem_clock": g.get("clocks.mem"),
            "gpu_temp": g.get("temperature.gpu"), "gpu_hotspot": lhm.get("gpu_hotspot_c") if lhm else None,
            "gpu_power_w": g.get("power.draw"), "gpu_power_limit_w": limit, "gpu_reasons": nv_decode_reasons(mask_i),
            "gpu_reasons_mask": mask_i, "gpu_pstate": g.get("pstate"), "gpu_mem_used_mb": g.get("memory.used"),
            "ram_used_gb": mem.get("used_gb"), "ram_total_gb": mem.get("total_gb"), "ram_pct": mem.get("pct"),
            "src": {"cpu": cpu_src, "gpu": (nv.mode if nv is not None and g else None), "lhm": bool(lhm),
                    "eff": "demo" if DEMO else ("lhm" if lhm and lhm.get("cpu_clock_mhz") else
                                                ("pdh" if eff else None))}}


def _sn_loop(stop_ev):
    while not stop_ev.is_set():
        t0 = time.time()
        with _SN_LOCK:
            explicit, iv, last_call = _SN["explicit"], _SN["interval"], _SN["last_call"]
        if not explicit and t0 - last_call > _SN_IDLE_STOP_S:
            break
        try:
            _sn_ensure_gpu()
            _sn_ensure_eff(stop_ev)
            with _SN_LOCK:
                due = time.time() >= _SN["lhm_next"] and time.time() - _SN["lhm_t"] >= 2.0
            if due:
                lhm_read()
            s = _sn_collect()
            with _SN_LOCK:
                _SN["latest"] = s
                if _SN["explicit"]:
                    _SN["series"].append(s)
            if explicit:
                emit("sensor", s)
        except Exception:
            log_exc("sensors loop")
        stop_ev.wait(max(0.05, iv - (time.time() - t0)))
    with _SN_LOCK:
        if _SN["stop"] is stop_ev:
            _SN["thread"] = None
            nv, _SN["nv"] = _SN["nv"], None
        else:
            nv = None
    if nv is not None:
        nv.stop()


def _sn_ensure_thread():
    with _SN_LOCK:
        t = _SN["thread"]
        if t is not None and t.is_alive() and not _SN["stop"].is_set():
            return
        ev = threading.Event()
        t = threading.Thread(target=_sn_loop, args=(ev,), name="volt-sensors", daemon=True)
        _SN["stop"], _SN["thread"] = ev, t
        _SN["eff_dead"] = False
    t.start()


def sensors_status():
    with _SN_LOCK:
        t = _SN["thread"]
        nv = _SN["nv"]
        return {"running": bool(t is not None and t.is_alive()), "recording": _SN["explicit"],
                "interval_ms": int(_SN["interval"] * 1000), "gpu_mode": nv.mode if nv is not None else None,
                "lhm": _SN["lhm"] is not None, "points": len(_SN["series"]), "started": _SN["started"]}


def sensors_start(interval_ms=1000):
    """Start recording a series (one point per interval, also emitted as 'sensor' events). Idempotent: a second
    call restarts the series with the new interval."""
    iv = clamp((safe_float(interval_ms, 1000.0) or 1000.0) / 1000.0, 0.1, 10.0)
    with _SN_LOCK:
        restart = abs(_SN["interval"] - iv) > 1e-6
        _SN["explicit"] = True
        _SN["interval"] = iv
        _SN["series"].clear()
        _SN["started"] = now_iso()
        _SN["last_call"] = time.time()
        nv, old_ev = None, None
        if restart:  # new interval: fresh worker (no stale long wait) and fresh stream (interval fixed per process)
            nv, _SN["nv"] = _SN["nv"], None
            old_ev, _SN["thread"] = _SN["stop"], None
            _SN["nv_retry_t"] = 0.0
    if old_ev is not None:
        old_ev.set()
    if nv is not None:
        nv.stop()
    _sn_ensure_thread()
    return sensors_status()


def sensors_stop():
    """Stop recording; returns the recorded series (list of samples). The GPU stream is closed so the dGPU can
    go back to sleep."""
    with _SN_LOCK:
        _SN["explicit"] = False
        series = list(_SN["series"])
        ev = _SN["stop"]
        nv, _SN["nv"] = _SN["nv"], None
        _SN["thread"] = None
        _SN["latest"] = None
        _SN["last_call"] = 0.0
    if ev is not None:
        ev.set()
    if nv is not None:
        nv.stop()
    return series


def sensors_sample():
    """One telemetry sample, returned at once: {t, cpu_util, cpu_eff_mhz, cpu_temp, cpu_power_w, gpu_util,
    gpu_clock, gpu_mem_clock, gpu_temp, gpu_hotspot, gpu_power_w, gpu_power_limit_w, gpu_reasons:[...],
    gpu_reasons_mask, gpu_pstate, gpu_mem_used_mb, ram_used_gb, ram_total_gb, ram_pct, src}.
    None means "not measured" (never a fake zero). Keeps the background worker alive while it is being called."""
    with _SN_LOCK:
        _SN["last_call"] = time.time()
        latest = _SN["latest"]
        iv = _SN["interval"]
    _sn_ensure_thread()
    if latest is not None and time.time() - latest["t"] < max(3.0, 3 * iv):
        return dict(latest)
    return _sn_collect(quick=True)


