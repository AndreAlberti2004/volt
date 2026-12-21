# ===========================================================================
# MODULE 15_probes.py
# ===========================================================================
# ---------------------------------------------------------------------------
# 15_probes: deep, read-only probes of the PC (B1).
#   CPU sets + PDH counters, background load, startup entries (Task Manager compatible toggles), installed
#   programs, Store apps, games (Steam VDF, Epic, Riot), per-app GPU preference, ICMP/TCP ping, gateway,
#   adapters, Wi-Fi, drives (+ NVMe SMART), TRIM, hibernation, VBS/Secure Boot/TPM, reboot pending, uptime,
#   antivirus (Security Center productState), event log signals, leftovers of old tweak guides.
# Every public function runs on Linux (demo data mirroring his laptop) and never raises.
# Writes (startup_enable / startup_raw_set / gpu_pref_set / remove_appx / uninstall_program) do NOT journal:
# callers journal. Under DRY_RUN writes go to an in-memory/DATA_DIR simulation that the readers overlay.
# Helper names: v2 names kept for ported code, new public helpers use the probe_ prefix, private ones _pb_.
# ---------------------------------------------------------------------------

_PB_LIVE = IS_WIN and not DEMO          # probes read the real machine (dry run reads too, it only never writes)
_PB_REG_SZ = 1
_PB_REG_EXPAND_SZ = 2
_PB_REG_BINARY = 3
_PB_REG_DWORD = 4
_PB_SIM_FILE = os.path.join(PATHS["cache"], "probes_sim.json")
_PB_SIM = {"data": None}
_PB_LOCK = threading.RLock()
_PB_CACHE = {}
_PB_ABSENT = object()


def _pb_safe(default):
    """Decorator: log the exception and return a copy of default (or default() when callable)."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception:
                log_exc("probe %s" % fn.__name__)
                return default() if callable(default) else copy.deepcopy(default)
        return wrapper
    return deco


def _pb_as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _pb_env(**kw):
    """Data for PowerShell goes through environment variables (never spliced into the script)."""
    return {"VOLT_ARG_" + k.upper(): ("" if v is None else str(v)) for k, v in kw.items()}


def _pb_cached(key, ttl, fn, force=False):
    now = time.time()
    with _PB_LOCK:
        hit = _PB_CACHE.get(key)
    if hit is not None and not force and now - hit[0] < ttl:
        return copy.deepcopy(hit[1])
    val = fn()
    with _PB_LOCK:
        _PB_CACHE[key] = (time.time(), val)
    return copy.deepcopy(val)


def _pb_sim_get(key):
    """Simulated value wrapper {"v": ...} or None when the simulation never touched this key."""
    with _PB_LOCK:
        if _PB_SIM["data"] is None:
            _PB_SIM["data"] = read_json(_PB_SIM_FILE, {}) or {}
        w = _PB_SIM["data"].get(key)
        return copy.deepcopy(w) if isinstance(w, dict) else None


def _pb_sim_set(key, value):
    with _PB_LOCK:
        if _PB_SIM["data"] is None:
            _PB_SIM["data"] = read_json(_PB_SIM_FILE, {}) or {}
        _PB_SIM["data"][key] = {"v": copy.deepcopy(value)}
        try:
            write_json(_PB_SIM_FILE, _PB_SIM["data"])
        except OSError:
            pass


def _pb_reg_get(hive, path, name):
    """(exists, value) from the real registry; never raises."""
    try:
        ok, v, _t = reg_read(hive, path, name)
        return bool(ok), v
    except Exception:
        return False, None


def _pb_int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _pb_sysdrive():
    return (os.environ.get("SystemDrive") or "C:").rstrip("\\")


# ---------------------------------------------------------------------------
# CPU sets (documented P-core / E-core map) and PDH performance counters
# ---------------------------------------------------------------------------

class _PB_CPU_SET(ctypes.Structure):
    _fields_ = [("Size", ctypes.c_uint32), ("Type", ctypes.c_uint32), ("Id", ctypes.c_uint32),
                ("Group", ctypes.c_uint16), ("LogicalProcessorIndex", ctypes.c_ubyte), ("CoreIndex", ctypes.c_ubyte),
                ("LastLevelCacheIndex", ctypes.c_ubyte), ("NumaNodeIndex", ctypes.c_ubyte),
                ("EfficiencyClass", ctypes.c_ubyte), ("AllFlags", ctypes.c_ubyte), ("Reserved", ctypes.c_uint32),
                ("AllocationTag", ctypes.c_uint64)]


def _pb_parse_cpu_sets(buf):
    """bytes from GetSystemCpuSetInformation -> rows. P = highest EfficiencyClass (all equal = not hybrid)."""
    rows, off, n, sz = [], 0, len(buf), ctypes.sizeof(_PB_CPU_SET)
    while off + 8 <= n:
        size, typ = struct.unpack_from("<II", buf, off)
        if size == 0:
            break
        if typ == 0 and size >= sz and off + sz <= n:
            cs = _PB_CPU_SET.from_buffer_copy(bytes(buf[off:off + sz]))
            rows.append({"cpu": cs.Group * 64 + cs.LogicalProcessorIndex, "group": cs.Group,
                         "index": cs.LogicalProcessorIndex, "core": cs.CoreIndex,
                         "efficiency_class": cs.EfficiencyClass,
                         "pdh": "%d,%d" % (cs.Group, cs.LogicalProcessorIndex)})
        off += size
    top = max([r["efficiency_class"] for r in rows] or [0])
    low = min([r["efficiency_class"] for r in rows] or [0])
    for r in rows:
        r["p"] = r["efficiency_class"] == top
        r["hybrid"] = top != low
    return rows


def _pb_demo_cpu_sets_bytes():
    """i7-13620H: 6 P-cores x 2 threads (class 1, LP 0-11) + 4 E-cores (class 0, LP 12-15)."""
    raw, lp = b"", 0
    for core in range(10):
        for _t in range(2 if core < 6 else 1):
            cs = _PB_CPU_SET(Size=32, Type=0, Id=256 + lp, Group=0, LogicalProcessorIndex=lp,
                             CoreIndex=core * 2 if core < 6 else 12 + core - 6,
                             EfficiencyClass=1 if core < 6 else 0)
            raw += bytes(cs)
            lp += 1
    return raw


@_pb_safe(list)
def cpu_sets():
    """[{cpu, core, efficiency_class, group, index, pdh, p, hybrid}] (cached; topology does not change)."""
    def _read():
        if not _PB_LIVE:
            return _pb_parse_cpu_sets(_pb_demo_cpu_sets_bytes())
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = k32.GetSystemCpuSetInformation
        fn.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
                       ctypes.c_uint32]
        fn.restype = ctypes.c_int32
        need = ctypes.c_uint32(0)
        fn(None, 0, ctypes.byref(need), None, 0)
        if not need.value:
            return []
        buf = (ctypes.c_ubyte * need.value)()
        if not fn(buf, need.value, ctypes.byref(need), None, 0):
            log("cpu_sets: GetSystemCpuSetInformation failed (%d)" % ctypes.get_last_error(), "warn")
            return []
        return _pb_parse_cpu_sets(bytes(buf)[:need.value])
    return _pb_cached("cpu_sets", 1e9, _read)


class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


PERF_PATHS = {
    "util": r"\Processor Information(_Total)\% Processor Utility",
    "perf": r"\Processor Information(_Total)\% Processor Performance",
    "freq": r"\Processor Information(_Total)\Processor Frequency",
    "limit": r"\Processor Information(_Total)\% Performance Limit",
    "limit_flags": r"\Processor Information(_Total)\Performance Limit Flags",
    "dpc": r"\Processor Information(_Total)\% DPC Time",
    "irq": r"\Processor Information(_Total)\% Interrupt Time",
    "core_perf": r"\Processor Information(*)\% Processor Performance",
    "core_freq": r"\Processor Information(*)\Processor Frequency",
    "core_dpc": r"\Processor Information(*)\% DPC Time",
    "core_irq": r"\Processor Information(*)\% Interrupt Time",
    "tz_hp": r"\Thermal Zone Information(*)\High Precision Temperature",
    "tz_k": r"\Thermal Zone Information(*)\Temperature",
    "tz_passive": r"\Thermal Zone Information(*)\% Passive Limit",
    "energy": r"\Energy Meter(*)\Power",
}


class PdhQuery:
    """Windows performance counters added by their ENGLISH names (PdhAddEnglishCounterW), so a PT-BR Windows
    works the same. paths: {key: counter path}. Wildcard paths return {instance: value}. Rate counters need two
    collects; the first happens here, so call collect() a second (or more) later. Missing counters are skipped."""
    FMT = 0x00000200 | 0x00008000        # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
    MORE_DATA = 0x800007D2

    def __init__(self, paths):
        self.ok = False
        self.counters = {}
        self.failed = {}
        self.hq = None
        self.pdh = None
        if not _PB_LIVE:
            return
        try:
            pdh = ctypes.WinDLL("pdh")
            pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
            pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_size_t,
                                                  ctypes.POINTER(ctypes.c_void_p)]
            pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
            pdh.PdhGetFormattedCounterValue.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                                        ctypes.POINTER(_PdhValue)]
            pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                                         ctypes.POINTER(ctypes.c_uint32),
                                                         ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
            pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
            for fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterValue",
                       "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):
                getattr(pdh, fn).restype = ctypes.c_uint32
            self.pdh = pdh
            hq = ctypes.c_void_p()
            st = pdh.PdhOpenQueryW(None, 0, ctypes.byref(hq))
            if st != 0:
                log("pdh open: 0x%08X" % st, "warn")
                return
            self.hq = hq
            for key, path in paths.items():
                hc = ctypes.c_void_p()
                st = pdh.PdhAddEnglishCounterW(hq, path, 0, ctypes.byref(hc))
                if st == 0:
                    self.counters[key] = (hc, "(*" in path)
                else:
                    self.failed[key] = "0x%08X" % st
            pdh.PdhCollectQueryData(hq)
            self.ok = bool(self.counters)
        except Exception as e:
            log("pdh init: %r" % e, "warn")

    def collect(self):
        res = {}
        if not self.ok:
            return res
        try:
            self.pdh.PdhCollectQueryData(self.hq)
        except Exception as e:
            log("pdh collect: %r" % e, "warn")
            return res
        for key, (hc, multi) in self.counters.items():
            try:
                if not multi:
                    v = _PdhValue()
                    if self.pdh.PdhGetFormattedCounterValue(hc, self.FMT, None, ctypes.byref(v)) == 0 \
                            and v.CStatus in (0, 1):
                        res[key] = v.doubleValue
                    continue
                size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
                st = self.pdh.PdhGetFormattedCounterArrayW(hc, self.FMT, ctypes.byref(size), ctypes.byref(count), None)
                if st != self.MORE_DATA or not size.value:
                    continue
                buf = (ctypes.c_byte * (size.value + 16))()
                st = self.pdh.PdhGetFormattedCounterArrayW(hc, self.FMT, ctypes.byref(size), ctypes.byref(count), buf)
                if st != 0:
                    continue
                items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
                d = {}
                for i in range(count.value):
                    it = items[i]
                    if it.FmtValue.CStatus in (0, 1) and it.szName:
                        name, k = it.szName, 1
                        while name in d:                      # legacy counters repeat names (svchost x40)
                            k += 1
                            name = "%s#%d" % (it.szName, k)
                        d[name] = it.FmtValue.doubleValue
                res[key] = d
            except Exception as e:
                log("pdh read %s: %r" % (key, e), "warn")
        return res

    def close(self):
        if self.hq is not None and self.pdh is not None:
            try:
                self.pdh.PdhCloseQuery(self.hq)
            except Exception:
                pass
        self.hq = None
        self.ok = False


def _pb_demo_counter(path, rnd):
    p = path.lower()
    if "processor frequency" in p:
        base = 2400.0
    elif "% processor performance" in p:
        base = 74.0
    elif "% processor utility" in p or "% processor time" in p:
        base = 30.0
    elif "% performance limit" in p:
        base = 100.0
    elif "dpc" in p or "interrupt" in p:
        base = 1.0
    elif "available mbytes" in p:
        base = 18300.0
    else:
        base = 0.0
    v = lambda: round(max(0.0, base * (1 + rnd.gauss(0, 0.05))), 3) if base and base != 100.0 else base
    if "(*" in path:
        return dict(("0,%d" % i, v()) for i in range(16))
    return v()


@_pb_safe(dict)
def pdh_sample(counter_paths, seconds=3, interval=1.0):
    """Sample English counter paths every `interval` seconds for `seconds`. -> {path: [values]} (wildcard paths
    give a list of {instance: value}). Counters that do not exist on this PC come back as empty lists."""
    paths = list(counter_paths)
    n = max(1, int(round(float(seconds) / max(0.1, float(interval)))))
    out = dict((p, []) for p in paths)
    if not _PB_LIVE:
        rnd = random.Random(7)
        for p in paths:
            out[p] = [_pb_demo_counter(p, rnd) for _ in range(n)]
        return out
    q = PdhQuery(dict((p, p) for p in paths))
    try:
        if not q.ok:
            return out
        for _ in range(n):
            time.sleep(interval)
            res = q.collect()
            for p in paths:
                if p in res:
                    out[p].append(res[p])
    finally:
        q.close()
    return out


def perf_digest(raw, topo=None):
    """Raw PERF_PATHS values -> effective clocks (Task Manager 'Speed'), split P/E with the CPU-set map,
    firmware performance limit, DPC/interrupt time (total and busiest CPU) and ACPI zones (labeled, not CPU temp).
    Note: perf_limit_pct = 100 does NOT mean 'no power limit' (PL1/PL2 are invisible to this counter)."""
    out = {}
    perf, freq = raw.get("perf"), raw.get("freq")
    if raw.get("util") is not None:
        out["cpu_util"] = round(raw["util"], 1)
    if perf is not None and freq:
        out["cpu_eff_mhz"] = int(round(freq * perf / 100.0))
    pmap = dict((r["pdh"], r) for r in (topo or []))
    hybrid = any(r.get("hybrid") for r in (topo or []))
    cp, cf = raw.get("core_perf") or {}, raw.get("core_freq") or {}
    p_eff, e_eff, all_eff = [], [], []
    for inst, pv in cp.items():
        if "_Total" in inst:
            continue
        f = cf.get(inst) or freq
        if not f:
            continue
        eff = f * pv / 100.0
        all_eff.append(eff)
        row = pmap.get(inst)
        if row is None or not hybrid or row.get("p"):
            p_eff.append(eff)
        else:
            e_eff.append(eff)
    if all_eff:
        out["cpu_eff_max_mhz"] = int(round(max(all_eff)))
    out["cpu_eff_mhz_p"] = int(round(sum(p_eff) / len(p_eff))) if p_eff else None
    out["cpu_eff_mhz_e"] = int(round(sum(e_eff) / len(e_eff))) if e_eff else None
    if topo:
        pt = [r for r in topo if r.get("p")]
        out["p_threads"] = len(pt)
        out["p_cores"] = len(set(r["core"] for r in pt))
        out["e_cores"] = len([r for r in topo if not r.get("p")]) if hybrid else 0
    if raw.get("limit") is not None:
        out["perf_limit_pct"] = round(raw["limit"], 1)
    if raw.get("limit_flags") is not None:
        out["perf_limit_flags"] = int(raw["limit_flags"])
    for key, name in (("dpc", "dpc_pct"), ("irq", "irq_pct")):
        if raw.get(key) is not None:
            out[name] = round(raw[key], 2)
        per = dict((k, v) for k, v in (raw.get("core_" + key) or {}).items() if "_Total" not in k)
        if per:
            worst = max(per, key=lambda k: per[k])
            out[name.replace("_pct", "_max_cpu_pct")] = round(per[worst], 2)
            out[name.replace("_pct", "_max_cpu")] = worst
    temps = {}
    for name, v in (raw.get("tz_hp") or {}).items():
        c = v / 10.0 - 273.15
        if 15.0 <= c < 130.0:
            temps[name] = round(c, 1)
    if not temps:
        for name, v in (raw.get("tz_k") or {}).items():
            c = v - 273.15
            if 15.0 <= c < 130.0:
                temps[name] = round(c, 1)
    if temps:
        out["acpi_zones_c"] = temps
        out["acpi_zone_max_c"] = max(temps.values())
    pas = raw.get("tz_passive") or {}
    if pas:
        out["acpi_passive_min_pct"] = round(min(pas.values()), 1)
    if raw.get("energy"):
        out["energy_meter_raw"] = dict((k, round(v, 1)) for k, v in raw["energy"].items())
    return out


@_pb_safe(dict)
def perf_snapshot(seconds=3):
    """{cpu_util, cpu_eff_mhz, cpu_eff_mhz_p, cpu_eff_mhz_e, perf_limit_pct, dpc_pct, irq_pct, dpc_max_cpu_pct...}
    averaged over `seconds` (DPC/IRQ need several seconds to be meaningful)."""
    seconds = max(1.0, float(seconds))
    if not _PB_LIVE:
        d = copy.deepcopy(_PB_DEMO_PERF)
        d["seconds"] = seconds
        return d
    q = PdhQuery(PERF_PATHS)
    try:
        if not q.ok:
            return {"error": "pdh unavailable", "seconds": seconds}
        time.sleep(seconds)
        raw = q.collect()
    finally:
        q.close()
    out = perf_digest(raw, cpu_sets())
    out["seconds"] = seconds
    return out


class _PB_MEMSTATUS(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32), ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64), ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64), ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64), ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def _pb_memory():
    m = _PB_MEMSTATUS()
    m.dwLength = ctypes.sizeof(m)
    if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)):
        return {}
    gb = 1024.0 ** 3
    return {"ram_pct": float(m.dwMemoryLoad), "ram_total_gb": round(m.ullTotalPhys / gb, 1),
            "ram_avail_gb": round(m.ullAvailPhys / gb, 1),
            "commit_pct": round(100.0 * (1 - m.ullAvailPageFile / float(m.ullTotalPageFile)), 1)
            if m.ullTotalPageFile else None}


_PB_PROC_NOEXT = {"idle", "system", "registry", "memcompression", "memory compression", "secure system", "vmmem",
                  "vmmemwsl", "_total"}


def _pb_proc_name(name):
    base = name.split("#")[0]
    if "." not in base and base.lower() not in _PB_PROC_NOEXT:
        return base + ".exe"
    return base


@_pb_safe(dict)
def background_snapshot(seconds=3, top=8):
    """{cpu_total, top_cpu:[{name, pid, cpu, mem_mb}], top_mem:[...], ram_pct, ram_avail_gb, ram_total_gb, source}.
    cpu is the share of the WHOLE CPU (0-100), averaged over `seconds`. Stdlib: PDH 'Process V2' (name:pid),
    then psutil, then the legacy 'Process' counterset aggregated by name."""
    if not _PB_LIVE:
        d = copy.deepcopy(_PB_DEMO_BACKGROUND)
        d["seconds"] = seconds
        return d
    ncpu = float(os.cpu_count() or 1)
    procs, cpu_total, source = [], None, None
    q = PdhQuery({"cpu_total": r"\Processor(_Total)\% Processor Time",
                  "p_cpu": r"\Process V2(*)\% Processor Time", "p_mem": r"\Process V2(*)\Working Set - Private"})
    try:
        if q.ok:
            time.sleep(max(1.0, float(seconds)))
            raw = q.collect()
            cpu_total = raw.get("cpu_total")
            if raw.get("p_cpu"):
                source = "pdh_v2"
                mem = raw.get("p_mem") or {}
                for inst, v in raw["p_cpu"].items():
                    if inst.startswith("_Total") or inst.lower().startswith("idle"):
                        continue
                    name, _, pid = inst.rpartition(":")
                    procs.append({"name": _pb_proc_name(name or inst), "pid": _pb_int(pid),
                                  "cpu": round(v / ncpu, 1), "mem_mb": int((mem.get(inst) or 0) / 1048576.0)})
    finally:
        q.close()
    if not procs and HAVE_PSUTIL:
        source = "psutil"
        plist = list(psutil.process_iter(["name", "pid"]))
        for p in plist:
            try:
                p.cpu_percent(None)
            except Exception:
                pass
        time.sleep(max(1.0, float(seconds)))
        for p in plist:
            try:
                mi = p.memory_info()
                procs.append({"name": p.info.get("name") or "?", "pid": p.pid,
                              "cpu": round(p.cpu_percent(None) / ncpu, 1),
                              "mem_mb": int(getattr(mi, "private", mi.rss) / 1048576.0)})
            except Exception:
                continue
    if not procs:
        q = PdhQuery({"p_cpu": r"\Process(*)\% Processor Time", "p_mem": r"\Process(*)\Working Set - Private"})
        try:
            if q.ok:
                source = "pdh_legacy"
                time.sleep(max(1.0, float(seconds)))
                raw = q.collect()
                agg = {}
                for inst, v in (raw.get("p_cpu") or {}).items():
                    base = inst.split("#")[0]
                    if base in ("_Total", "Idle"):
                        continue
                    a = agg.setdefault(base, {"name": _pb_proc_name(base), "pid": None, "cpu": 0.0, "mem_mb": 0})
                    a["cpu"] += v / ncpu
                    a["mem_mb"] += int(((raw.get("p_mem") or {}).get(inst) or 0) / 1048576.0)
                procs = [dict(a, cpu=round(a["cpu"], 1)) for a in agg.values()]
        finally:
            q.close()
    out = {"cpu_total": round(cpu_total, 1) if cpu_total is not None else
           (round(sum(p["cpu"] for p in procs), 1) if procs else None),
           "top_cpu": sorted(procs, key=lambda p: -p["cpu"])[:top],
           "top_mem": sorted(procs, key=lambda p: -p["mem_mb"])[:top],
           "n_processes": len(procs), "source": source, "seconds": seconds}
    try:
        out.update(_pb_memory())
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# System state: uptime, pending reboot, hibernation, TRIM, VBS / Secure Boot / TPM
# ---------------------------------------------------------------------------

@_pb_safe(None)
def uptime_days():
    """Days since the last real boot (Fast Startup 'Shut down' does not reset it; 'Restart' does)."""
    if not _PB_LIVE:
        return 1.0
    k32 = ctypes.WinDLL("kernel32")
    k32.GetTickCount64.restype = ctypes.c_uint64
    return round(k32.GetTickCount64() / 86400000.0, 1)


_PB_REBOOT_LABELS = {
    "cbs": L("Windows component update waiting for restart", "Atualização de componente do Windows aguardando reinício"),
    "cbs_pkgs": L("Windows packages waiting for restart", "Pacotes do Windows aguardando reinício"),
    "wu": L("Windows Update needs a restart", "O Windows Update precisa reiniciar"),
    "wu_post": L("Windows Update will finish after a restart", "O Windows Update vai terminar depois de reiniciar"),
    "updexe": L("An update installer is waiting for a restart", "Um instalador de atualização está aguardando reinício"),
    "rename": L("Computer rename waiting for restart", "Troca do nome do computador aguardando reinício"),
    "pfro": L("Files waiting to be replaced at restart (common, usually harmless)",
              "Arquivos aguardando substituição no reinício (comum, geralmente inofensivo)"),
}


@_pb_safe(list)
def reboot_pending():
    """[{id, label:L, strong}] ; strong=False for the noisy PendingFileRenameOperations signal."""
    if not _PB_LIVE:
        return []
    ids = []
    cv = r"SOFTWARE\Microsoft\Windows\CurrentVersion"
    if reg_key_exists("HKLM", cv + r"\Component Based Servicing\RebootPending"):
        ids.append("cbs")
    if reg_key_exists("HKLM", cv + r"\Component Based Servicing\PackagesPending"):
        ids.append("cbs_pkgs")
    if reg_key_exists("HKLM", cv + r"\WindowsUpdate\Auto Update\RebootRequired"):
        ids.append("wu")
    if reg_key_exists("HKLM", cv + r"\WindowsUpdate\Auto Update\PostRebootReporting"):
        ids.append("wu_post")
    ok, v = _pb_reg_get("HKLM", r"SOFTWARE\Microsoft\Updates", "UpdateExeVolatile")
    if ok and _pb_int(v, 0):
        ids.append("updexe")
    cn = r"SYSTEM\CurrentControlSet\Control\ComputerName"
    a = _pb_reg_get("HKLM", cn + r"\ActiveComputerName", "ComputerName")[1]
    b = _pb_reg_get("HKLM", cn + r"\ComputerName", "ComputerName")[1]
    if a and b and str(a).upper() != str(b).upper():
        ids.append("rename")
    ok, v = _pb_reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager", "PendingFileRenameOperations")
    if ok and v:
        ids.append("pfro")
    return [{"id": i, "label": _PB_REBOOT_LABELS[i], "strong": i != "pfro"} for i in ids]


@_pb_safe(lambda: {"enabled": None, "type": None, "size": None})
def hibernate_info():
    """{enabled, type: "full"|"reduced"|None, type_source, size (bytes of hiberfil.sys), size_pct_of_ram,
    fast_startup, ram_bytes}. HiberFileType 1 = reduced, 2 = full; inferred from the file size when absent."""
    if not _PB_LIVE:
        return copy.deepcopy(_PB_DEMO_HIBERNATE)
    p = r"SYSTEM\CurrentControlSet\Control\Power"
    ok_en, en = _pb_reg_get("HKLM", p, "HibernateEnabled")
    ok_t, typ = _pb_reg_get("HKLM", p, "HiberFileType")
    fs_ok, fast = _pb_reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled")
    path = _pb_sysdrive() + "\\hiberfil.sys"
    try:
        size = os.stat(path).st_size
    except FileNotFoundError:
        size = 0
    except OSError:
        size = None
    ram = None
    try:
        m = _PB_MEMSTATUS()
        m.dwLength = ctypes.sizeof(m)
        if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)):
            ram = int(m.ullTotalPhys)
    except Exception:
        pass
    enabled = bool(en) if ok_en else (bool(size) if size is not None else None)
    pct = round(100.0 * size / ram, 1) if size and ram else None
    htype = {1: "reduced", 2: "full"}.get(_pb_int(typ)) if ok_t else None
    source = "registry" if htype else None
    if not htype and enabled and pct:
        htype, source = ("reduced" if pct < 30 else "full"), "inferred"
    return {"enabled": enabled, "type": htype, "type_source": source, "size": size, "size_pct_of_ram": pct,
            "fast_startup": bool(fast) if fs_ok else None, "ram_bytes": ram}


@_pb_safe(None)
def trim_enabled():
    """True when NTFS sends TRIM (DisableDeleteNotification = 0). Registry first, fsutil as fallback. None = unknown."""
    if not _PB_LIVE:
        return True
    ok, v = _pb_reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "DisableDeleteNotification")
    if ok and v is not None:
        return _pb_int(v, 1) == 0
    rc, out, _err = run([sys_exe("fsutil.exe"), "behavior", "query", "DisableDeleteNotify"], timeout=10)
    m = re.search(r"NTFS\s+DisableDeleteNotify\s*=\s*(\d)", out or "") or \
        re.search(r"DisableDeleteNotify\s*=\s*(\d)", out or "")
    return (m.group(1) == "0") if m else None


_PB_TRIM_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$t = Get-ScheduledTask -TaskPath '\Microsoft\Windows\Defrag\' -TaskName 'ScheduledDefrag' -ErrorAction SilentlyContinue
$e = Get-WinEvent -FilterHashtable @{ LogName='Application'; ProviderName='Microsoft-Windows-Defrag'; Id=258 } -MaxEvents 1 -ErrorAction SilentlyContinue
$r = [ordered]@{ task = "$($t.State)"; last = $(if ($e) { $e.TimeCreated.ToUniversalTime().ToString('o') }) }
$r | ConvertTo-Json -Compress
"""


@_pb_safe(dict)
def probe_trim_info():
    """{trim, task_state ("Ready"/"Disabled"/...), last_retrim (ISO UTC or None)} for the STO-3 check."""
    if not _PB_LIVE:
        return {"trim": True, "task_state": "Ready", "last_retrim": "2026-10-27T13:02:11Z"}
    d = ps_json(_PB_TRIM_PS, timeout=40) or {}
    return {"trim": trim_enabled(), "task_state": d.get("task") or None, "last_retrim": d.get("last")}


_PB_VBS_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$r = [ordered]@{}
try { $d = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard -ErrorAction Stop
  $r.vbs = [int]$d.VirtualizationBasedSecurityStatus
  $r.run = @($d.SecurityServicesRunning | ForEach-Object { [int]$_ })
  $r.conf = @($d.SecurityServicesConfigured | ForEach-Object { [int]$_ })
  $r.avail = @($d.AvailableSecurityProperties | ForEach-Object { [int]$_ }) } catch { $r.dg_err = "$($_.Exception.Message)" }
try { $t = Get-Tpm -ErrorAction Stop; $r.tpm_present = [bool]$t.TpmPresent; $r.tpm_ready = [bool]$t.TpmReady } catch {}
try { $w = Get-CimInstance -Namespace root\cimv2\Security\MicrosoftTpm -ClassName Win32_Tpm -ErrorAction Stop
  if ($w) { $r.tpm_spec = "$($w.SpecVersion)" } } catch {}
try { $r.hv = [bool](Get-CimInstance Win32_ComputerSystem -ErrorAction Stop).HypervisorPresent } catch {}
try { $r.db2023 = [Text.Encoding]::ASCII.GetString((Get-SecureBootUEFI -Name db -ErrorAction Stop).Bytes) -match 'Windows UEFI CA 2023' } catch {}
try { $r.kek2023 = [Text.Encoding]::ASCII.GetString((Get-SecureBootUEFI -Name KEK -ErrorAction Stop).Bytes) -match 'KEK 2K CA 2023' } catch {}
$r | ConvertTo-Json -Compress -Depth 4
"""


@_pb_safe(dict)
def vbs_state():
    """{vbs_running, hvci, secure_boot, tpm, uefica2023_status, ...} (Win32_DeviceGuard + registry + Get-Tpm)."""
    if not _PB_LIVE:
        return copy.deepcopy(_PB_DEMO_VBS)
    d = ps_json(_PB_VBS_PS, timeout=60) or {}
    run_ids = [_pb_int(x) for x in _pb_as_list(d.get("run"))]
    conf_ids = [_pb_int(x) for x in _pb_as_list(d.get("conf"))]
    avail = [_pb_int(x) for x in _pb_as_list(d.get("avail"))]
    ok_sb, sb = _pb_reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\SecureBoot\State", "UEFISecureBootEnabled")
    ok_ca, ca = _pb_reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\SecureBoot\Servicing", "UEFICA2023Status")
    uefi = None
    try:
        ft = ctypes.c_int(0)
        if ctypes.WinDLL("kernel32").GetFirmwareType(ctypes.byref(ft)):
            uefi = ft.value == 2
    except Exception:
        pass
    spec = d.get("tpm_spec") or ""
    present = d.get("tpm_present")
    if present is None and spec:
        present = True
    ready = d.get("tpm_ready")
    tpm20 = spec.strip().startswith("2.0") if spec else None
    vbs = d.get("vbs")
    return {"vbs_running": (vbs == 2) if vbs is not None else None, "vbs_status": vbs,
            "hvci": (2 in run_ids) if vbs is not None else None, "hvci_configured": 2 in conf_ids,
            "cred_guard": 1 in run_ids, "dma_protection": (3 in avail) if avail else None,
            "hypervisor": d.get("hv"), "secure_boot": bool(sb) if ok_sb else None, "uefi": uefi,
            "tpm": bool(present and (ready is not False) and (tpm20 is not False)) if present is not None else None,
            "tpm_present": present, "tpm_ready": ready, "tpm_spec": spec or None,
            "uefica2023_status": str(ca) if ok_ca and ca is not None else None,
            "db2023": d.get("db2023"), "kek2023": d.get("kek2023"), "error": d.get("dg_err")}


# ---------------------------------------------------------------------------
# Startup entries: Run keys, Startup folders, Store app startup tasks, logon/boot scheduled tasks.
# Toggles write exactly what Task Manager writes (StartupApproved 12-byte value / StartupTask State).
# ---------------------------------------------------------------------------

SA_BASE = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
_PB_SA_HKLM = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
STARTUP_RUN = [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run", "64", "HKCU", SA_BASE + r"\Run"),
               ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "64", "HKLM", _PB_SA_HKLM + r"\Run"),
               ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "32", "HKLM",
                _PB_SA_HKLM + r"\Run32")]
_PB_RUNONCE = [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\RunOnce"),
               ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce")]
UWP_STARTUP = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"


def _pb_startup_folders():
    return [("HKCU", os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"),
             SA_BASE + r"\StartupFolder"),
            ("HKLM", os.path.expandvars(r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs\StartUp"),
             _PB_SA_HKLM + r"\StartupFolder")]


def exe_from_command(cmd):
    """Executable (or DLL for rundll32) named by a command line; handles quotes, .exe/.cmd/.bat/.com."""
    cmd = os.path.expandvars((cmd or "").strip())
    if not cmd:
        return ""
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        exe, rest = (cmd[1:end], cmd[end + 1:]) if end > 0 else (cmd.strip('"'), "")
    else:
        m = re.match(r"(.+?\.(?:exe|cmd|bat|com))(?=\s|$)", cmd, re.I)
        if m:
            exe, rest = m.group(1), cmd[m.end():]
        else:
            parts = cmd.split(" ", 1)
            exe, rest = parts[0], (parts[1] if len(parts) > 1 else "")
    if os.path.basename(exe.replace("\\", "/")).lower() in ("rundll32.exe", "rundll32"):
        m = re.match(r'\s*"?([^",]+?\.dll)', rest, re.I)
        if m:
            return m.group(1)
    return exe


def _pb_lnk_target(path):
    """(target, arguments) from a .lnk file (MS-SHLLINK LinkInfo + string data), (None, None) on failure."""
    try:
        with open(path, "rb") as f:
            data = f.read(65536)
    except OSError:
        return None, None
    try:
        if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C:
            return None, None
        flags = struct.unpack_from("<I", data, 0x14)[0]
        off = 0x4C
        if flags & 0x1:                                   # HasLinkTargetIDList
            off += 2 + struct.unpack_from("<H", data, off)[0]
        target = None
        if flags & 0x2:                                   # HasLinkInfo
            li = off
            li_size, li_hdr, li_flags, _vol, base_off = struct.unpack_from("<IIIII", data, li)
            if li_flags & 0x1:
                if li_hdr >= 0x24:
                    uoff = struct.unpack_from("<I", data, li + 0x1C)[0]
                    if uoff:
                        end = li + uoff
                        while end + 1 < len(data) and data[end:end + 2] != b"\0\0":
                            end += 2
                        target = data[li + uoff:end].decode("utf-16-le", "replace")
                if not target and base_off:
                    end = data.index(b"\0", li + base_off)
                    target = data[li + base_off:end].decode("mbcs" if IS_WIN else "latin-1", "replace")
            off += li_size
        unicode = bool(flags & 0x80)
        strings = {}
        for bit, name in ((0x4, "name"), (0x8, "relpath"), (0x10, "workdir"), (0x20, "args")):
            if flags & bit:
                n = struct.unpack_from("<H", data, off)[0]
                off += 2
                raw = data[off:off + (n * 2 if unicode else n)]
                off += n * 2 if unicode else n
                strings[name] = raw.decode("utf-16-le" if unicode else "latin-1", "replace")
        if not target and strings.get("relpath"):
            target = os.path.normpath(os.path.join(os.path.dirname(path), strings["relpath"]))
        return target, strings.get("args")
    except (struct.error, ValueError, IndexError):
        return None, None


def _pb_approved_enabled(data):
    """StartupApproved value: byte 0 low bit set = disabled (03/07), even (02/06) = enabled. Missing = enabled."""
    if not data:
        return True
    return (data[0] & 1) == 0


_PB_R_VPN = (r"\b(sophos ?connect|scgui|openvpn\w*|org\.openvpn\.client|windscribe|x-?vpn|nordvpn|protonvpn|"
             r"expressvpn|surfshark|wireguard|forticlient|globalprotect|pangpa|anyconnect|vpnui|ssl ?vpn)\b")
_PB_STARTUP_RULES = [
    (_PB_R_VPN, None,
     L("VPN client. Keep at logon only the one(s) you really use; several VPNs start with Windows on this PC.",
       "Cliente de VPN. Deixe iniciando com o Windows só a(s) que você usa de verdade; várias VPNs sobem junto com o "
       "Windows neste PC.")),
    (r"\b(lghub\w*|logitech ?g ?hub|g ?hub)\b", None,
     L("Logitech G HUB. Keep it only if you still use a Logitech device (your mouse is a VXE).",
       "Logitech G HUB. Mantenha só se ainda usa algum aparelho Logitech (seu mouse é um VXE).")),
    (r"\b(hpseu\w*|hp ?system ?event ?utility)\b", "keep",
     L("Needed for the OMEN key and the Fn hotkeys. Turn it off only if you never use them.",
       "Necessário para a tecla OMEN e os atalhos Fn. Desligue só se você nunca usa.")),
    (r"\b(intel\W*graphics ?software|intelgraphicssoftware|igcc\w*)\b", None,
     L("Intel graphics tray app. The driver works without it, so it is your call.",
       "Painel da Intel na bandeja. O driver funciona sem ele, então a decisão é sua.")),
    (r"\b(microsoft\.lists|onedrive\.sync\.service)\b", "off",
     L("OneDrive sync service for Microsoft Lists. Turn it off unless you use Lists.",
       "Serviço de sincronização do OneDrive para o Microsoft Lists. Desligue, a não ser que você use o Lists.")),
    (r"\b(epicgameslauncher|epic ?games|curseforge|hyperx ?ngenuity|hyperxngenuity|ngenuity\w*|ms ?teams|teams)\b",
     "off", L("You asked to keep this out of Windows startup.",
              "Você pediu para deixar isso fora da inicialização do Windows.")),
    (r"\b(securityhealth\w*|windows ?defender)\b", "keep",
     L("Windows Security icon. Keep it.", "Ícone da Segurança do Windows. Mantenha.")),
    (r"\b(rtkaud\w*|realtek\w*|nahimic|dolby|synaptics|elan\w*|etdctrl|igfx\w*|nvidia|nvbackend|omen|hp ?hotkey|"
     r"armoury|vantage|legion|msi ?center|alienware|razer ?synapse|corsair|icue|steelseries|wooting|vxe)\b", "keep",
     L("Driver or hardware helper (audio, touchpad, keys, GPU). Keep it.",
       "Ajudante de driver ou de hardware (áudio, touchpad, teclas, GPU). Mantenha.")),
    (r"\b(myhp|hpaudioswitch|hp ?audio ?switch|hppchardwarediagnostics\w*|hpcdxsupport\w*)\b", "off",
     L("HP extra (myHP, Audio Switch, diagnostics notifications). Safe to turn off.",
       "Extra da HP (myHP, Audio Switch, avisos de diagnóstico). Pode desligar sem problema.")),
    (r"\b(yourphone|phone ?link|crossdevice|m365companions|windowsterminal|gamingapp)\b", "off",
     L("Windows extra that does not need to start with Windows.",
       "Extra do Windows que não precisa iniciar junto com o sistema.")),
    (r"\b(spotify\w*|microsoftedgeautolaunch\w*|riot ?client\w*|ea ?app|eadesktop|origin|ubisoft|uplay|"
     r"battle\.?net|gog ?galaxy|opera\w* ?assistant|browser ?assistant|adobe\w*|acrobat|creative ?cloud|itunes\w*|"
     r"skype|cortana|zoom|grammarly|docker|anydesk|teamviewer|ccleaner\w*|utorrent|qbittorrent|driver ?booster|"
     r"iobit)\b", "off",
     L("Not needed at logon. The app still works normally when you open it.",
       "Não precisa iniciar com o Windows. O app funciona normalmente quando você abre.")),
]
_PB_NO_RULE = L("Your call: VOLT has no rule for this item.", "Decisão sua: o VOLT não tem regra para este item.")


def startup_verdict(entry_or_text):
    """(verdict, reason:L) ; verdict "keep" | "off" | None (your call). Word-bounded rules (v2 matched substrings:
    'logi' in --opened-at-login, 'driver' in Driver Booster, 'teams' in TeamSpeak, 'omen' in Moment)."""
    if isinstance(entry_or_text, dict):
        e = entry_or_text
        txt = "%s %s %s %s" % (e.get("name", ""), e.get("aname", ""), e.get("command", ""), e.get("exe", ""))
    else:
        txt = str(entry_or_text or "")
    txt = txt.replace("_", " ")                               # Store ids: Microsoft.WindowsTerminal_8wekyb3d8bbwe
    for pat, verdict, reason in _PB_STARTUP_RULES:
        if re.search(pat, txt, re.I):
            return verdict, reason
    return None, _PB_NO_RULE


def _pb_mk_run(hive, key, bits, ahive, apath, name, cmd, raw):
    return {"id": "run:%s:%s:%s" % (hive, bits, name), "kind": "run", "name": name, "command": cmd,
            "exe": exe_from_command(cmd), "hive": hive, "location": "%s\\%s" % (hive, key), "ahive": ahive,
            "apath": apath, "aname": name, "can_toggle": True, "needs_admin": hive == "HKLM", "_raw": raw}


def _pb_mk_folder(hive, folder, apath, fname, raw):
    full = os.path.join(folder, fname)
    target, args = _pb_lnk_target(full) if fname.lower().endswith(".lnk") else (full, None)
    cmd = ('"%s" %s' % (target, args)).strip() if target and args else (target or full)
    return {"id": "folder:%s:%s" % (hive, fname), "kind": "folder", "name": os.path.splitext(fname)[0],
            "command": cmd, "exe": target or full, "hive": hive, "location": folder, "ahive": hive, "apath": apath,
            "aname": fname, "can_toggle": True, "needs_admin": hive == "HKLM", "_raw": raw}


def _pb_mk_uwp(pkg, task, state, multi):
    pname = re.sub(r"_[a-z0-9]{13}$", "", pkg)
    nice = appx_nice(pname)
    return {"id": "uwp:%s:%s" % (pkg, task), "kind": "uwp", "name": nice + (" (%s)" % task if multi else ""),
            "command": pkg, "exe": "", "hive": "HKCU", "location": "Store app", "aname": task,
            "upath": UWP_STARTUP + "\\" + pkg + "\\" + task, "can_toggle": state not in (3, 4),
            "needs_admin": False, "_raw": state}


def _pb_mk_task(path, name, state, exe, args):
    cmd = ('"%s" %s' % (exe, args or "")).strip() if exe else ""
    return {"id": "task:%s%s" % (path, name), "kind": "task", "name": name, "command": cmd,
            "exe": os.path.expandvars(exe or ""), "hive": "HKLM", "location": "Task Scheduler " + path,
            "tpath": path, "tname": name, "aname": name, "can_toggle": True, "needs_admin": True,
            "_raw": str(state or "").lower() != "disabled"}


_PB_TASKS_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$out = @(Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' -and
  @($_.Triggers | Where-Object { $_.CimClass.CimClassName -in @('MSFT_TaskLogonTrigger','MSFT_TaskBootTrigger') }).Count -gt 0 } |
  ForEach-Object { $a = @($_.Actions | Where-Object { $_.Execute }) | Select-Object -First 1
    [ordered]@{ path = "$($_.TaskPath)"; name = "$($_.TaskName)"; state = "$($_.State)"; exe = "$($a.Execute)"; args = "$($a.Arguments)" } })
ConvertTo-Json -InputObject $out -Compress -Depth 3
"""


def _pb_tasks_live():
    return [_pb_mk_task(t.get("path") or "\\", t.get("name") or "", t.get("state"), t.get("exe"), t.get("args"))
            for t in _pb_as_list(ps_json(_PB_TASKS_PS, timeout=60)) if isinstance(t, dict) and t.get("name")]


def _pb_raw_bin(hive, path, name):
    ok, v = _pb_reg_get(hive, path, name)
    if ok and isinstance(v, (bytes, bytearray)):
        return list(bytes(v))
    return None


def _pb_startup_base(force=False):
    """Entries with their REAL raw approval state in '_raw' (before the dry-run overlay)."""
    if not _PB_LIVE:
        return _pb_demo_startup()
    out = []
    for hive, key, bits, ahive, apath in STARTUP_RUN:
        for name, (val, _t) in sorted((reg_values(hive, key) or {}).items()):
            if name:
                out.append(_pb_mk_run(hive, key, bits, ahive, apath, name, str(val), _pb_raw_bin(ahive, apath, name)))
    for hive, key in _PB_RUNONCE:
        for name, (val, _t) in sorted((reg_values(hive, key) or {}).items()):
            if name:
                e = _pb_mk_run(hive, key, "once", hive, "", name, str(val), None)
                e.update(id="runonce:%s:%s" % (hive, name), kind="runonce", can_toggle=False)
                out.append(e)
    for hive, folder, apath in _pb_startup_folders():
        try:
            files = sorted(f for f in os.listdir(folder) if f.lower() != "desktop.ini")
        except OSError:
            files = []
        for f in files:
            out.append(_pb_mk_folder(hive, folder, apath, f, _pb_raw_bin(hive, apath, f)))
    for pkg in reg_subkeys("HKCU", UWP_STARTUP) or []:
        tasks = []
        for task in reg_subkeys("HKCU", UWP_STARTUP + "\\" + pkg) or []:
            ok, st = _pb_reg_get("HKCU", UWP_STARTUP + "\\" + pkg + "\\" + task, "State")
            if ok:
                tasks.append((task, _pb_int(st, 0)))
        for task, st in tasks:
            out.append(_pb_mk_uwp(pkg, task, st, len(tasks) > 1))
    out.extend(_pb_cached("startup_tasks", 60, _pb_tasks_live, force=force))
    return out


def _pb_startup_public(e):
    raw = e.pop("_raw", None)
    if DRY_RUN:
        w = _pb_sim_get("su:" + e["id"])
        if w is not None:
            raw = w["v"]
    if e["kind"] in ("run", "folder"):
        e["enabled"] = _pb_approved_enabled(raw)
    elif e["kind"] == "uwp":
        e["state"] = raw
        e["enabled"] = raw in (2, 4)
    elif e["kind"] == "task":
        e["enabled"] = bool(raw)
    else:
        e["enabled"] = True
    e["verdict"], e["reason"] = startup_verdict(e)
    return e


@_pb_safe(list)
def startup_entries(force=False):
    """[{id, name, command, exe, location, enabled, kind, hive, verdict, reason:L, can_toggle, needs_admin, ...}]
    kind: run | runonce (read-only) | folder | uwp | task (logon/boot scheduled task, non-Microsoft)."""
    return [_pb_startup_public(e) for e in _pb_startup_base(force)]


def _pb_startup_find(sid):
    for e in _pb_startup_base():
        if e["id"] == sid:
            return e
    for e in _pb_startup_base(force=True):
        if e["id"] == sid:
            return e
    return None


def _pb_task_state_live(e):
    d = ps_json("$t = Get-ScheduledTask -TaskPath $env:VOLT_ARG_TP -TaskName $env:VOLT_ARG_TN "
                "-ErrorAction SilentlyContinue; ConvertTo-Json -InputObject @{ state = \"$($t.State)\" } -Compress",
                timeout=30, env=_pb_env(tp=e["tpath"], tn=e["tname"])) or {}
    st = str(d.get("state") or "")
    return None if not st else st.lower() != "disabled"


@_pb_safe(None)
def startup_raw_get(sid):
    """Current raw state for the journal: run/folder -> list of bytes of the StartupApproved value or None (absent
    = enabled); uwp -> State int; task -> True/False (enabled). Dry run returns the simulated value."""
    e = _pb_startup_find(sid)
    if e is None:
        return None
    if DRY_RUN:
        w = _pb_sim_get("su:" + sid)
        if w is not None:
            return w["v"]
        return e.get("_raw")
    if e["kind"] in ("run", "folder"):
        return _pb_raw_bin(e["ahive"], e["apath"], e["aname"])
    if e["kind"] == "uwp":
        ok, st = _pb_reg_get("HKCU", e["upath"], "State")
        return _pb_int(st) if ok else None
    if e["kind"] == "task":
        return _pb_task_state_live(e)
    return None


def _pb_raw_is(e, want):
    now = startup_raw_get(e["id"])
    if e["kind"] in ("run", "folder"):
        return (now is None and want is None) or (now is not None and want is not None and list(now) == list(want))
    return now == want


@_pb_safe(False)
def startup_raw_set(sid, raw):
    """Write back a raw state captured by startup_raw_get (undo). Verified by reading it back."""
    e = _pb_startup_find(sid)
    if e is None or not e.get("can_toggle"):
        return False
    if e["kind"] in ("run", "folder") and raw is not None:
        raw = [int(b) & 0xFF for b in raw]
    if DRY_RUN:
        _pb_sim_set("su:" + sid, raw)
        return True
    _PB_CACHE.pop("startup_tasks", None)
    if e["kind"] in ("run", "folder"):
        if raw is None:
            reg_delete_value(e["ahive"], e["apath"], e["aname"])
        else:
            reg_write(e["ahive"], e["apath"], e["aname"], bytes(raw), _PB_REG_BINARY)
    elif e["kind"] == "uwp":
        if raw is None:
            return True
        reg_write("HKCU", e["upath"], "State", int(raw), _PB_REG_DWORD)
    elif e["kind"] == "task":
        if raw is None:
            return True
        rc, out, err = run([sys_exe("schtasks.exe"), "/Change", "/TN", e["tpath"] + e["tname"],
                            "/ENABLE" if raw else "/DISABLE"], timeout=30)
        if rc != 0:
            log("startup task %s: rc %s %s" % (e["tname"], rc, (err or out or "").strip()[:200]), "warn")
    ok = _pb_raw_is(e, raw)
    if not ok:
        log("startup_raw_set %s: read-back mismatch" % sid, "warn")
    return ok


def _pb_startup_raw_for(e, on):
    if e["kind"] in ("run", "folder"):
        if on:
            return [2] + [0] * 11
        ft = int((time.time() + 11644473600) * 10000000)          # FILETIME of now, like Task Manager
        return [3, 0, 0, 0] + list(ft.to_bytes(8, "little"))
    if e["kind"] == "uwp":
        return 2 if on else 1
    return bool(on)


@_pb_safe(False)
def startup_enable(sid, on):
    """Enable/disable one startup entry the Task Manager way. No journal here: callers journal (raw_get first)."""
    e = _pb_startup_find(sid)
    if e is None or not e.get("can_toggle"):
        return False
    return startup_raw_set(sid, _pb_startup_raw_for(e, on))


# ---------------------------------------------------------------------------
# Installed programs (uninstall registry) and Store apps
# ---------------------------------------------------------------------------

UNINSTALL_KEYS = [("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "64"),
                  ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", "32"),
                  ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Uninstall", "64")]

_PB_AV_RE = re.compile(r"\b(mcafee (livesafe|total protection|antivirus)|norton|avast|avg (antivirus|internet security)|"
                       r"kaspersky|bitdefender|eset|webroot|trend micro|sophos (home|endpoint|anti-?virus|intercept)|"
                       r"panda (dome|antivirus|free)|malwarebytes|rav (endpoint|antivirus)|reason ?labs)\b", re.I)
_PB_AV_EXCLUDE = re.compile(r"\b(vpn|connect|webadvisor)\b", re.I)

PROGRAM_VERDICTS = [
    (_PB_R_VPN, None, L("VPN client. Keep it if you use it (work VPN?).",
                        "Cliente de VPN. Mantenha se você usa (VPN do trabalho?).")),
    (r"\bwebadvisor\b", "off", L("Browser add-on that came with the PC. It is not an antivirus.",
                                 "Extensão de navegador que veio com o PC. Não é antivírus.")),
    (r"\b(omen|hp system event utility|nvidia|intel|realtek|dolby|synaptics|elan|steam|epic games launcher|riot|"
     r"faceit|battleye|easy ?anti-?cheat|visual c\+\+|directx|python|anaconda|git|microsoft edge|webview2|"
     r"windows (driver|sdk|software development|subsystem|pc health|app runtime|desktop runtime)|office|"
     r"microsoft 365|vulkan|physx)\b|(?<!\w)\.net\b", "keep",
     L("Driver, runtime, game platform or anti-cheat. Keep it.",
       "Driver, runtime, plataforma de jogos ou anti-cheat. Mantenha.")),
    (r"\b(mcafee|norton|wildtangent|booking\.com|candy crush|hp jumpstart|hp connection optimizer|"
     r"hp privacy settings|hp documentation|hp system default settings|cyberlink|keeper|dropbox promotion|trial|"
     r"tiktok|instagram|disney\+?|prime video|solitaire|clipchamp|linkedin|facebook|messenger)\b", "off",
     L("Bundled or trial software. Safe to uninstall.", "Programa de fábrica ou de teste. Pode desinstalar sem problema.")),
    (r"\b(avast|avg|kaspersky|bitdefender|eset|malwarebytes|hp support assistant|hp wolf|hp sure|hp audio switch|"
     r"hp quickdrop|hp smart|myhp|onedrive|teams|skype|spotify|opera|ccleaner|driver booster|iobit|razer cortex)\b",
     "maybe", L("Optional. Uninstall it if you do not use it.", "Opcional. Desinstale se você não usa.")),
]


def program_verdict(name, publisher=""):
    """(verdict "keep"|"off"|"maybe"|None, reason:L or None). Word-bounded ('git' no longer matches 'Digital')."""
    txt = "%s %s" % (name or "", publisher or "")
    for pat, verdict, reason in PROGRAM_VERDICTS:
        if re.search(pat, name or "", re.I) or (verdict is None and re.search(pat, txt, re.I)):
            return verdict, reason
    return None, None


def _pb_fmt_install_date(v):
    s = str(v or "")
    if re.match(r"^\d{8}$", s):
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:])
    return s[:10]


def _pb_programs_live():
    seen, out = set(), []
    for hive, base, bits in UNINSTALL_KEYS:
        for sk in reg_subkeys(hive, base) or []:
            vals = reg_values(hive, base + "\\" + sk) or {}

            def g(n, _vals=vals):
                v, t = _vals.get(n, (None, None))
                if t == _PB_REG_EXPAND_SZ and isinstance(v, str):
                    v = os.path.expandvars(v)
                return v
            name = str(g("DisplayName") or "").strip()
            if not name or _pb_int(g("SystemComponent"), 0) == 1 or g("ParentKeyName"):
                continue
            if str(g("ReleaseType") or "").lower() in ("update", "hotfix", "security update", "service pack"):
                continue
            key = (name.lower(), str(g("DisplayVersion") or ""))
            if key in seen:
                continue
            seen.add(key)
            out.append(_pb_mk_program(hive, bits, base, sk, name, g("Publisher"), g("DisplayVersion"),
                                      g("EstimatedSize"), g("InstallDate"), g("UninstallString"),
                                      g("QuietUninstallString"), g("InstallLocation"), g("NoRemove"),
                                      g("WindowsInstaller")))
    return out


def _pb_mk_program(hive, bits, base, sk, name, pub, ver, size_kb, inst, unin, quiet, loc, noremove=None, msi=None):
    verdict, reason = program_verdict(name, pub)
    size_mb = round((_pb_int(size_kb, 0) or 0) / 1024.0, 1)
    return {"id": "%s%s:%s" % (hive, bits, sk), "name": name, "publisher": str(pub or ""), "version": str(ver or ""),
            "size_mb": size_mb, "installed": _pb_fmt_install_date(inst), "hive": hive, "wow64": bits == "32",
            "uninstall_cmd": str(unin or ""), "quiet_cmd": str(quiet or ""), "location": str(loc or ""),
            "key": "%s\\%s\\%s" % (hive, base, sk), "no_remove": _pb_int(noremove, 0) == 1,
            "msi": _pb_int(msi, 0) == 1, "verdict": verdict, "reason": reason,
            "av_product": bool(_PB_AV_RE.search(name) and not _PB_AV_EXCLUDE.search(name)),
            "vpn": bool(re.search(_PB_R_VPN, name, re.I))}


@_pb_safe(list)
def programs_list(force=False):
    """[{id, name, publisher, version, size_mb, installed, hive, uninstall_cmd, quiet_cmd, verdict, reason, ...}]
    id is stable across runs ("HKLM64:<subkey>"). Cached 30 s."""
    if not _PB_LIVE:
        rows = [_pb_mk_program(h, b, "demo", sk, n, p, v, kb, d, u, "", loc) for (h, b, sk, n, p, v, kb, d, u, loc)
                in _PB_DEMO_PROGRAMS]
    else:
        rows = _pb_cached("programs", 30, _pb_programs_live, force=force)
    rows.sort(key=lambda p: p["name"].lower())
    return rows


_PB_MSI = re.compile(r"^\s*\"?(?:[a-z]:\\[^\"]*\\)?msiexec(?:\.exe)?\"?\s+/[IX]\s*(\{[0-9A-F-]{36}\})", re.I)


def normalize_uninstall(cmd, expand=os.path.expandvars):
    """Registry UninstallString -> a command line CreateProcess parses correctly (no cmd.exe): env vars expanded,
    unquoted exe paths with spaces quoted, MSI /I (repair) switched to /X (remove)."""
    cmd = expand((cmd or "").strip())
    m = _PB_MSI.match(cmd)
    if m:
        return "MsiExec.exe /X%s" % m.group(1).upper()
    if cmd.startswith('"'):
        return cmd
    m = re.match(r"(.+?\.(?:exe|cmd|bat))(\s.*)?$", cmd, re.I)
    if m and " " in m.group(1):
        return '"%s"%s' % (m.group(1), m.group(2) or "")
    return cmd


def _pb_pin_system_tool(cmdline):
    """Bare msiexec/cmd/rundll32 -> absolute System32 path (CreateProcess would search python.exe's folder first,
    which is user-writable under Anaconda)."""
    m = re.match(r'^\s*"?(?:[a-z]:\\windows\\system32\\)?(msiexec|cmd|rundll32)(?:\.exe)?"?(?=\s|$)', cmdline, re.I)
    if not m:
        return cmdline
    return '"%s"%s' % (sys_exe(m.group(1).lower() + ".exe"), cmdline[m.end():])


def _pb_launch_unelevated(cmdline):
    """Start a command line without admin rights: 85_launcher's launch_unelevated() when present, else hand a
    .cmd file to the (unelevated) Explorer shell."""
    fn = globals().get("launch_unelevated")
    if callable(fn):
        return bool(fn(cmdline)), "launcher"
    path = os.path.join(PATHS["cache"], "uninstall_%s.cmd" % ts_compact())
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("@echo off\nchcp 65001 >nul\nstart \"\" %s\n" % cmdline.replace("%", "%%"))
    explorer = sys_exe("explorer")  # absolute path from GetSystemDirectoryW, not the SystemRoot env var
    subprocess.Popen([explorer, path], creationflags=CREATE_NO_WINDOW)
    return True, "explorer"


@_pb_safe(lambda: {"ok": False, "error": L("Unexpected error while starting the uninstaller.",
                                           "Erro inesperado ao abrir o desinstalador.")})
def uninstall_program(prog_id, quiet=False):
    """Launch a program's own uninstaller (interactive by default). Never via cmd.exe /c. HKLM entries run
    elevated; HKCU entries (writable by any user process) are started WITHOUT admin rights."""
    p = None
    for row in programs_list(force=True):
        if row["id"] == prog_id:
            p = row
            break
    if p is None:
        return {"ok": False, "error": L("Program not found in the current list.", "Programa não encontrado na lista atual.")}
    raw = p["quiet_cmd"] if quiet and p["quiet_cmd"] else p["uninstall_cmd"]
    if not raw or p.get("no_remove"):
        return {"ok": False, "error": L("This program has no uninstall command.",
                                        "Este programa não tem comando de desinstalação.")}
    cmdline = _pb_pin_system_tool(normalize_uninstall(raw)) if IS_WIN else normalize_uninstall(raw)
    res = {"ok": False, "id": prog_id, "name": p["name"], "cmd": cmdline, "hive": p["hive"],
           "elevated": p["hive"] == "HKLM", "simulated": False}
    if DRY_RUN or not IS_WIN:
        res.update(ok=True, simulated=True)
        return res
    if p["hive"] != "HKLM":
        ok, method = _pb_launch_unelevated(cmdline)
        res.update(ok=ok, elevated=False, method=method)
        return res
    sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    subprocess.Popen(cmdline, cwd=sysdir, close_fds=True)
    res.update(ok=True, method="direct")
    return res


APPX_NAMES = {"Disney.37853FC22B2CE": "Disney+", "BytedancePte.Ltd.TikTok": "TikTok", "Facebook.InstagramBeta": "Instagram",
              "AmazonVideo.PrimeVideo": "Prime Video", "Microsoft.BingNews": "Microsoft News",
              "Microsoft.BingWeather": "Weather", "Microsoft.GetHelp": "Get Help", "Microsoft.Getstarted": "Tips",
              "Microsoft.MicrosoftSolitaireCollection": "Solitaire Collection", "Microsoft.People": "People",
              "Microsoft.WindowsFeedbackHub": "Feedback Hub", "Clipchamp.Clipchamp": "Clipchamp",
              "Microsoft.Todos": "To Do", "Microsoft.PowerAutomateDesktop": "Power Automate",
              "Microsoft.MicrosoftOfficeHub": "Microsoft 365 (Office)", "SpotifyAB.SpotifyMusic": "Spotify",
              "Microsoft.549981C3F5F10": "Cortana", "Microsoft.YourPhone": "Phone Link", "MSTeams": "Microsoft Teams",
              "Microsoft.OutlookForWindows": "Outlook (new)", "AD2F1837.HPPrivacySettings": "HP Privacy Settings",
              "AD2F1837.HPJumpStarts": "HP JumpStarts", "AD2F1837.HPQuickDrop": "HP QuickDrop", "AD2F1837.myHP": "myHP",
              "AD2F1837.HPSupportAssistant": "HP Support Assistant", "AD2F1837.OMENCommandCenter": "OMEN Gaming Hub",
              "AD2F1837.HPPCHardwareDiagnosticsWindows": "HP PC Hardware Diagnostics",
              "Microsoft.XboxGamingOverlay": "Xbox Game Bar", "Microsoft.GamingApp": "Xbox",
              "Microsoft.ZuneVideo": "Movies & TV", "Microsoft.MicrosoftStickyNotes": "Sticky Notes",
              "MicrosoftCorporationII.QuickAssist": "Quick Assist", "Microsoft.WindowsMaps": "Maps",
              "Microsoft.MixedReality.Portal": "Mixed Reality Portal", "Microsoft.SkypeApp": "Skype",
              "Microsoft.M365Companions": "Microsoft 365 Companions", "MicrosoftWindows.CrossDevice": "Cross Device",
              "33C30B79.HyperXNGenuity": "HyperX NGENUITY", "Microsoft.Copilot": "Copilot",
              "Microsoft.BingSearch": "Bing Search", "Microsoft.WindowsTerminal": "Windows Terminal",
              "Claude": "Claude"}
APPX_VERDICTS = [
    (r"OMENCommandCenter|NVIDIA|Realtek|Dolby|Intel|WindowsStore|DesktopAppInstaller|WindowsTerminal|Calculator|Photos|"
     r"Paint|Notepad|ScreenSketch|SecHealth|Xbox\.TCUI|XboxIdentityProvider|GamingApp|StorePurchaseApp|HEIF|VP9|"
     r"WebMedia|WebpImage|AV1|HEVC|RawImage|Winget|HyperXNGenuity", "keep"),
    (r"BingNews|Getstarted|Solitaire|People|Clipchamp|549981C3F5F10|HPPrivacySettings|HPJumpStarts|Disney|TikTok|"
     r"Instagram|Facebook|AmazonVideo|PrimeVideo|CandyCrush|king\.com|LinkedIn|MixedReality|SkypeApp|Messenger|"
     r"WindowsMaps", "off"),
    (r"BingWeather|GetHelp|FeedbackHub|Todos|PowerAutomate|OfficeHub|Spotify|YourPhone|MSTeams|OutlookForWindows|"
     r"HPQuickDrop|myHP|HPSupportAssistant|HPPCHardwareDiagnostics|XboxGamingOverlay|ZuneVideo|ZuneMusic|QuickAssist|"
     r"StickyNotes|M365Companions|CrossDevice|Copilot|BingSearch", "maybe"),
]
_PB_APPX_REASONS = {
    "keep": L("Part of Windows, a driver panel or something you use. Keep it.",
              "Parte do Windows, painel de driver ou algo que você usa. Mantenha."),
    "off": L("Preinstalled extra. Safe to remove.", "Extra pré-instalado. Pode remover sem problema."),
    "maybe": L("Optional. Remove it if you do not use it.", "Opcional. Remova se você não usa."),
}


def appx_verdict(name):
    for pat, verdict in APPX_VERDICTS:
        if re.search(pat, name or "", re.I):
            return verdict
    return None


def appx_nice(name):
    if name in APPX_NAMES:
        return APPX_NAMES[name]
    head, _, base = (name or "").partition(".")
    if not base or re.match(r"^[0-9A-F]{8,}$", base):
        base = head
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base)


_PB_APPX_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$prov = @{}
try { Get-AppxProvisionedPackage -Online -ErrorAction Stop | ForEach-Object { $prov[$_.DisplayName] = $true } } catch {}
$out = @(Get-AppxPackage | Where-Object { -not $_.IsFramework -and "$($_.SignatureKind)" -eq 'Store' } | ForEach-Object {
  [ordered]@{ Name = "$($_.Name)"; Full = "$($_.PackageFullName)"; Version = "$($_.Version)"; NonRemovable = [bool]$_.NonRemovable; Prov = [bool]$prov["$($_.Name)"] } })
ConvertTo-Json -InputObject $out -Compress -Depth 3
"""


def _pb_mk_appx(name, full, version, removable=True, provisioned=False):
    v = appx_verdict(name)
    return {"id": "appx:" + name, "name": name, "nice": appx_nice(name), "full": full, "version": version,
            "removable": removable, "provisioned": provisioned, "verdict": v, "reason": _PB_APPX_REASONS.get(v)}


@_pb_safe(list)
def appx_list(force=False):
    """Store apps of the current user: [{id, name, nice, full, version, removable, provisioned, verdict, reason}]."""
    if not _PB_LIVE:
        rows = [_pb_mk_appx(n, "%s_%s_x64__%s" % (n, v, h), v, True, n.startswith("Microsoft."))
                for n, v, h in _PB_DEMO_APPX]
    else:
        def _read():
            out = []
            for p in _pb_as_list(ps_json(_PB_APPX_PS, timeout=120)):
                if isinstance(p, dict) and p.get("Name"):
                    out.append(_pb_mk_appx(p["Name"], p.get("Full") or "", str(p.get("Version") or ""),
                                           not p.get("NonRemovable"), bool(p.get("Prov"))))
            return out
        rows = _pb_cached("appx", 60, _read, force=force)
    rows.sort(key=lambda p: p["nice"].lower())
    return rows


_PB_PKG_RE = re.compile(r"^[A-Za-z0-9._~-]{3,200}$")


@_pb_safe(lambda: {"ok": False, "detail": "error"})
def remove_appx(id_or_full, deprovision=False):
    """Remove a Store app for this user (and optionally stop it coming back for new users). Accepts an id from
    appx_list() or a PackageFullName; the name is validated and passed as an environment variable."""
    full, name = id_or_full, None
    if str(id_or_full).startswith("appx:"):
        row = next((a for a in appx_list(force=True) if a["id"] == id_or_full), None)
        if row is None:
            return {"ok": False, "detail": "not found"}
        full, name = row["full"], row["name"]
    if not _PB_PKG_RE.match(full or ""):
        return {"ok": False, "detail": "invalid package name"}
    if DRY_RUN:
        return {"ok": True, "simulated": True, "full": full}
    script = "Remove-AppxPackage -Package $env:VOLT_ARG_PKG -ErrorAction Stop; 'OK'"
    rc, out, err = ps_run(script, timeout=180, env=_pb_env(pkg=full))
    ok = "OK" in (out or "")
    if ok and deprovision and name and _PB_PKG_RE.match(name):
        ps_run("Get-AppxProvisionedPackage -Online | Where-Object DisplayName -eq $env:VOLT_ARG_NAME | "
               "Remove-AppxProvisionedPackage -Online | Out-Null", timeout=180, env=_pb_env(name=name))
    _PB_CACHE.pop("appx", None)
    return {"ok": ok, "simulated": False, "full": full, "detail": (err or out or "").strip()[-300:]}


# ---------------------------------------------------------------------------
# Games (Steam VDF, Epic, Riot, custom) and per-app GPU preference
# ---------------------------------------------------------------------------

GPU_PREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
KNOWN_GAME_EXES = {
    "730": [r"game\bin\win64\cs2.exe"], "570": [r"game\bin\win64\dota2.exe"],
    "1422450": [r"game\bin\win64\deadlock.exe"], "440": ["tf_win64.exe"], "252490": ["RustClient.exe"],
    "578080": [r"TslGame\Binaries\Win64\TslGame.exe"], "1172470": ["r5apex.exe"], "359550": ["RainbowSix.exe"],
    "271590": ["GTA5.exe"], "1091500": [r"bin\x64\Cyberpunk2077.exe"], "1245620": [r"Game\eldenring.exe"],
    "202970": ["t6mp.exe", "t6sp.exe", "t6zm.exe"],
    "289070": [r"Base\Binaries\Win64Steam\CivilizationVI.exe", r"Base\Binaries\Win64Steam\CivilizationVI_DX12.exe"],
    "244210": ["acs.exe"], "252950": [r"Binaries\Win64\RocketLeague.exe"],
}
_PB_HELPER_EXE = re.compile(r"^(unins\d*|uninstall\w*|setup\w*|install\w*|\w*redist\w*|vc_?redist\w*|dxsetup|"
                            r"\w*crash\w*|\w*report\w*|\w*launcher\w*|\w*helper|\w*updater?\w*|easyanticheat\w*|"
                            r"\w*anticheat\w*|eac_?\w*|battleye\w*|beservice\w*|cefsharp\w*|\w*webhelper|prereq\w*|"
                            r"dotnet\w*|directx\w*|touchup|cleanup|\w*editor|\w*server|dedicated\w*|\w*sdk\w*|"
                            r"\w*tool(s|kit)?|\w*config\w*|\w*benchmark\w*|\w*_x86|\w*32|start_protected_game)\.exe$",
                            re.I)


def probe_is_helper_exe(name):
    """True for installers, crash reporters, launchers, anti-cheat stubs... (whole-name match: keeps Peace.exe)."""
    return bool(_PB_HELPER_EXE.match(os.path.basename(str(name).replace("\\", "/"))))


def _pb_main_exes(folder, depth=5, limit_entries=20000):
    """Top 1-3 non-helper exes >= 2 MB within 70% of the largest one (multi-renderer games get all pinned)."""
    found, stack, seen = [], [(folder, 0)], 0
    while stack and seen < limit_entries:
        d, lvl = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    seen += 1
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if lvl < depth:
                                stack.append((e.path, lvl + 1))
                        elif e.name.lower().endswith(".exe") and not probe_is_helper_exe(e.name):
                            sz = e.stat(follow_symlinks=False).st_size
                            if sz >= 2 * 1024 * 1024:
                                found.append((sz, e.path))
                    except OSError:
                        continue
        except OSError:
            continue
    if not found:
        return []
    found.sort(reverse=True)
    top = found[0][0]
    return [p for sz, p in found[:3] if sz >= 0.7 * top]


_PB_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|(//[^\n]*)', re.S)


def vdf_loads(text):
    """Tiny Valve KeyValues (VDF/ACF) parser: nested dicts of strings; handles escaped quotes and comments."""
    stack, cur, key = [], {}, None
    for m in _PB_VDF_TOKEN.finditer(text or ""):
        s, brace, comment = m.group(1), m.group(2), m.group(3)
        if comment:
            continue
        if brace == "{":
            new = {}
            cur[key if key is not None else ""] = new
            stack.append(cur)
            cur, key = new, None
        elif brace == "}":
            cur, key = (stack.pop() if stack else cur), None
        else:
            s = s.replace('\\"', '"').replace("\\\\", "\\")
            if key is None:
                key = s
            else:
                cur[key] = s
                key = None
    return cur


def probe_steam_libraries(vdf_text):
    """libraryfolders.vdf -> [(path, [appids])] (new and pre-2021 formats)."""
    lf = vdf_loads(vdf_text)
    root = lf.get("libraryfolders") or lf.get("LibraryFolders") or {}
    libs = []
    for k, v in root.items():
        if isinstance(v, dict) and v.get("path"):
            libs.append((os.path.normpath(v["path"]) if IS_WIN else v["path"], sorted((v.get("apps") or {}).keys())))
        elif isinstance(v, str) and k.isdigit():
            libs.append((v, []))
    return libs


def probe_steam_manifest(acf_text):
    """appmanifest_*.acf -> {appid, name, installdir, installed, fully_installed, state_flags}. StateFlags bits:
    1 uninstalled, 2 update required, 4 fully installed, 1024 updating, 2048 uninstalling. Mid-update (1026) keeps
    its exe on disk, so only 1 and 2048 exclude a game."""
    st = vdf_loads(acf_text).get("AppState") or {}
    flags = _pb_int(st.get("StateFlags"), 0) or 0
    return {"appid": st.get("appid"), "name": st.get("name"), "installdir": st.get("installdir"),
            "installed": not (flags & (1 | 2048)), "fully_installed": bool(flags & 4), "state_flags": flags}


def _pb_steam_root():
    for hive, path, name in (("HKCU", r"Software\Valve\Steam", "SteamPath"),
                             ("HKLM", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        ok, v = _pb_reg_get(hive, path, name)
        if ok and v and os.path.isdir(str(v)):
            return os.path.normpath(str(v))
    for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Steam"), r"C:\Program Files (x86)\Steam"):
        if os.path.isdir(p):
            return p
    return None


_PB_STEAM_SKIP = re.compile(r"steamworks|redistributable|proton|runtime|dedicated server|soundtrack|\bsdk\b", re.I)


def _pb_read_text(path, enc="utf-8"):
    try:
        with open(path, "r", encoding=enc, errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _pb_steam_games():
    root = _pb_steam_root()
    if not root:
        return []
    libs = [root]
    txt = _pb_read_text(os.path.join(root, "steamapps", "libraryfolders.vdf"))
    for p, _apps in (probe_steam_libraries(txt) if txt else []):
        if os.path.normcase(p) not in [os.path.normcase(x) for x in libs]:
            libs.append(p)
    games = []
    for lib in libs:
        sa = os.path.join(lib, "steamapps")
        try:
            names = [f for f in os.listdir(sa) if f.startswith("appmanifest_") and f.endswith(".acf")]
        except OSError:
            continue
        for fn in names:
            man = probe_steam_manifest(_pb_read_text(os.path.join(sa, fn)) or "")
            if not man["installed"] or not man["installdir"] or _PB_STEAM_SKIP.search(man["name"] or ""):
                continue
            folder = os.path.join(sa, "common", man["installdir"])
            known = [os.path.join(folder, r) for r in KNOWN_GAME_EXES.get(str(man["appid"]), [])]
            exes = [p for p in known if os.path.exists(p)] or (_pb_main_exes(folder) if os.path.isdir(folder) else [])
            if exes:
                games.append({"id": "steam:%s" % man["appid"], "name": man["name"] or man["installdir"],
                              "exe": exes[0], "exes": exes, "source": "Steam", "appid": str(man["appid"]),
                              "folder": folder})
    return games


def _pb_epic_games():
    d = os.path.expandvars(r"%PROGRAMDATA%\Epic\EpicGamesLauncher\Data\Manifests")
    out = []
    try:
        files = [f for f in os.listdir(d) if f.endswith(".item")]
    except OSError:
        return out
    for fn in files:
        try:
            j = json.loads(_pb_read_text(os.path.join(d, fn), "utf-8-sig") or "{}")
        except ValueError:
            continue
        loc, exe = j.get("InstallLocation") or "", j.get("LaunchExecutable") or ""
        cats = " ".join(j.get("AppCategories") or [])
        if not loc or not exe or j.get("bIsIncompleteInstall") or ("games" not in cats and cats):
            continue
        p = os.path.normpath(os.path.join(loc, exe))
        if os.path.exists(p):
            out.append({"id": "epic:%s" % (j.get("AppName") or fn), "name": j.get("DisplayName") or os.path.basename(p),
                        "exe": p, "exes": [p], "source": "Epic", "appid": str(j.get("AppName") or ""), "folder": loc})
    return out


def _pb_riot_games():
    out = []
    meta = os.path.expandvars(r"%PROGRAMDATA%\Riot Games\Metadata")
    for product, rel, nice, default in (
            ("valorant.live", r"ShooterGame\Binaries\Win64\VALORANT-Win64-Shipping.exe", "VALORANT",
             r"C:\Riot Games\VALORANT\live"),
            ("league_of_legends.live", r"Game\League of Legends.exe", "League of Legends",
             r"C:\Riot Games\League of Legends")):
        txt = _pb_read_text(os.path.join(meta, product, product + ".product_settings.yaml")) or ""
        m = re.search(r'product_install_full_path:\s*"?([^"\r\n]+)', txt)
        for cand in ([m.group(1).strip()] if m else []) + [default]:
            p = os.path.normpath(os.path.join(cand, rel))
            if os.path.exists(p):
                out.append({"id": "riot:%s" % product.split(".")[0], "name": nice, "exe": p, "exes": [p],
                            "source": "Riot", "appid": "", "folder": cand})
                break
    return out


def _pb_games_live():
    games = []
    for fn in (_pb_steam_games, _pb_epic_games, _pb_riot_games):
        try:
            games.extend(fn())
        except Exception:
            log_exc("game scan %s" % fn.__name__)
    for p in settings_get("custom_games", []) or []:
        if isinstance(p, str) and os.path.exists(p):
            games.append({"id": "custom:%s" % hashlib.sha1(p.lower().encode("utf-8")).hexdigest()[:10],
                          "name": os.path.splitext(os.path.basename(p))[0], "exe": p, "exes": [p],
                          "source": "custom", "appid": "", "folder": os.path.dirname(p)})
    return games


@_pb_safe(list)
def games_list(force=False):
    """[{id, name, exe, exes, source, appid, folder, drive}] (Steam, Epic, Riot, custom). Cached 60 s."""
    if not _PB_LIVE:
        st = r"c:\program files (x86)\steam\steamapps\common"
        games = []
        for appid, name, inst, rels in _PB_DEMO_GAMES:
            folder = st + "\\" + inst
            exes = [folder + "\\" + r for r in rels]
            games.append({"id": "steam:" + appid, "name": name, "exe": exes[0], "exes": exes, "source": "Steam",
                          "appid": appid, "folder": folder})
    else:
        games = _pb_cached("games", 60, _pb_games_live, force=force)
    seen, out = set(), []
    for g in games:
        k = g["exe"].lower()
        if k not in seen:
            seen.add(k)
            g["drive"] = g["exe"][:1].upper() if re.match(r"^[A-Za-z]:", g["exe"]) else None
            out.append(g)
    out.sort(key=lambda g: g["name"].lower())
    return out


def probe_dx_parse(s):
    """'GpuPreference=2;SwapEffectUpgradeEnable=1;' -> ordered {key: value} (strings)."""
    out = {}
    for part in str(s or "").split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


def probe_dx_format(d):
    return "".join("%s=%s;" % (k, v) for k, v in d.items())


def _pb_gpu_name_ok(exe):
    s = str(exe or "")
    if s == "DirectXUserGlobalSettings":
        return True
    return bool(re.match(r"^[A-Za-z]:\\", s)) and len(s) < 1024 and "\n" not in s and "\r" not in s


def _pb_gpu_raw(exe):
    """Current REG_SZ (or None when absent), dry-run overlay included."""
    if DRY_RUN:
        w = _pb_sim_get("gpu:" + exe.lower())
        if w is not None:
            return w["v"]
    if not _PB_LIVE:
        return _PB_DEMO_GPU_PREF.get(exe.lower())
    ok, v = _pb_reg_get("HKCU", GPU_PREF_KEY, exe)
    return str(v) if ok and v is not None else None


@_pb_safe(dict)
def gpu_pref_get(exe):
    """{key: value} of the per-app graphics setting (GpuPreference: 0 Windows decides, 1 power saving / iGPU,
    2 high performance / dGPU; other values = set in Windows Settings, leave alone). {} when absent.
    exe may also be 'DirectXUserGlobalSettings' (SwapEffectUpgradeEnable / VRROptimizeEnable live there)."""
    if not _pb_gpu_name_ok(exe):
        return {}
    return probe_dx_parse(_pb_gpu_raw(exe))


@_pb_safe(False)
def gpu_pref_set(exe, mapping_or_none):
    """Merge {key: value} into the REG_SZ (value None removes that key, other keys are kept); None deletes the
    whole value. No journal here: callers journal gpu_pref_get() first. Verified by reading back."""
    if not _pb_gpu_name_ok(exe):
        return False
    if mapping_or_none is None:
        new = None
    else:
        cur = gpu_pref_get(exe)
        for k, v in mapping_or_none.items():
            if v is None:
                cur.pop(k, None)
            else:
                cur[str(k)] = str(v)
        new = probe_dx_format(cur) if cur else None
    if DRY_RUN:
        _pb_sim_set("gpu:" + exe.lower(), new)
        return True
    if new is None:
        reg_delete_value("HKCU", GPU_PREF_KEY, exe)
    else:
        reg_write("HKCU", GPU_PREF_KEY, exe, new, _PB_REG_SZ)
    ok = probe_dx_parse(_pb_gpu_raw(exe)) == probe_dx_parse(new)
    if not ok:
        log("gpu_pref_set read-back mismatch for %s" % exe, "warn")
    return ok


# ---------------------------------------------------------------------------
# Network: ICMP with sub-millisecond timing, TCP fallback, gateway, adapters, Wi-Fi
# ---------------------------------------------------------------------------

def probe_icmp_rtt_ms(api_ms, wall_ms):
    """IcmpSendEcho reports whole ms (0 = under 1 ms). The perf_counter wall time around the blocking call is
    precise but can be inflated by preemption, so clamp it to the window the integer allows (api-1 .. api+1)."""
    lo, hi = max(0.0, api_ms - 1.0), api_ms + 1.0
    return round(min(max(wall_ms, lo), hi), 3)


def _pb_icmp_windows(ip, count, interval, timeout_ms):
    iph = ctypes.WinDLL("iphlpapi", use_last_error=True)
    iph.IcmpCreateFile.restype = ctypes.c_void_p
    iph.IcmpCreateFile.argtypes = []
    iph.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint16, ctypes.c_void_p,
                                 ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    iph.IcmpSendEcho.restype = ctypes.c_uint32
    iph.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
    h = iph.IcmpCreateFile()
    if not h or h == ctypes.c_void_p(-1).value:
        return None
    addr = struct.unpack("<I", socket.inet_aton(ip))[0]
    payload = ctypes.create_string_buffer(b"VOLT-PING-32-BYTES-PAYLOAD-DATA!", 32)
    reply = ctypes.create_string_buffer(256)                 # >= sizeof(ICMP_ECHO_REPLY) 40 + 32 + 8

    def once():
        t0 = time.perf_counter()
        n = iph.IcmpSendEcho(h, addr, payload, 32, None, reply, 256, int(timeout_ms))
        wall = (time.perf_counter() - t0) * 1000.0
        if n == 0:
            return None
        _raddr, status, rtt = struct.unpack_from("<III", reply.raw, 0)
        return probe_icmp_rtt_ms(float(rtt), wall) if status == 0 else None
    try:
        once()                                               # warm-up (ARP, first call), not counted
        out = []
        for i in range(count):
            t0 = time.perf_counter()
            out.append(once())
            spent = time.perf_counter() - t0
            if i < count - 1 and interval > spent:
                time.sleep(interval - spent)
        return out
    finally:
        iph.IcmpCloseHandle(h)


def _pb_tcp_ping(ip, count, interval, timeout_ms, port=443):
    rtts = []
    for i in range(count):
        t0 = time.perf_counter()
        try:
            s = socket.create_connection((ip, port), timeout=timeout_ms / 1000.0)
            s.close()
            rtts.append(round((time.perf_counter() - t0) * 1000.0, 3))
        except ConnectionRefusedError:                       # an RST is a valid round trip
            rtts.append(round((time.perf_counter() - t0) * 1000.0, 3))
        except OSError:
            rtts.append(None)
        if i < count - 1:
            time.sleep(interval)
    return rtts


def _pb_demo_rtts(ip, count):
    rnd = random.Random(sum(map(ord, ip)))
    if ip.startswith("192.168.") or ip.startswith("10."):
        base, sd = 0.33, 0.04
    elif ip == "1.1.1.1":
        base, sd = 2.0, 0.4
    elif ip == "8.8.8.8":
        base, sd = 2.7, 0.5
    else:
        base, sd = 18.0, 3.0
    return [None if rnd.random() < 0.005 else round(base + abs(rnd.gauss(0, sd)), 3) for _ in range(count)]


@_pb_safe(list)
def icmp_ping(host, count=20, interval=0.1, timeout_ms=1000):
    """[rtt_ms float (3 decimals, sub-ms resolution) | None per lost reply]. ICMP via IcmpSendEcho (no admin);
    falls back to TCP 443 connect time when every ICMP echo is dropped. Accepts hostnames."""
    count = max(1, int(count))
    if not host:
        return []
    if not _PB_LIVE:
        return _pb_demo_rtts(str(host), count)
    try:
        ip = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    except (OSError, IndexError):
        log("ping: cannot resolve %s" % host, "warn")
        return [None] * count
    rtts = _pb_icmp_windows(ip, count, interval, timeout_ms) if IS_WIN else None
    if not rtts or all(r is None for r in rtts):
        tcp = _pb_tcp_ping(ip, count, interval, timeout_ms)
        if any(r is not None for r in tcp) or not rtts:
            return tcp
    return rtts


def ping_stats(rtts):
    """{n, lost, loss, avg, min, max, p50, p95, p99, jitter, sub_ms, spikes} ; nearest-rank percentiles, jitter =
    mean absolute difference of consecutive replies; 3 decimals below 10 ms; sub_ms = median under 1 ms."""
    if not rtts:
        return None
    got = [float(r) for r in rtts if r is not None]
    n = len(rtts)
    res = {"n": n, "lost": n - len(got), "loss": round(100.0 * (n - len(got)) / n, 1)}
    if not got:
        res.update(avg=None, min=None, max=None, p50=None, p95=None, p99=None, jitter=None, sub_ms=None, spikes=0)
        return res
    s = sorted(got)

    def pct(p):
        return s[min(len(s) - 1, max(0, int(math.ceil(p / 100.0 * len(s))) - 1))]
    nd = 3 if s[-1] < 10 else 1
    jit = [abs(a - b) for a, b in zip(got[1:], got[:-1])]
    p50 = pct(50)
    res.update(avg=round(sum(got) / len(got), nd), min=round(s[0], nd), max=round(s[-1], nd), p50=round(p50, nd),
               p95=round(pct(95), nd), p99=round(pct(99), nd),
               jitter=round(sum(jit) / len(jit), nd) if jit else 0.0, sub_ms=p50 < 1.0,
               spikes=sum(1 for x in got if x > p50 + max(10.0, 3 * (pct(75) - pct(25)))))
    return res


def probe_fmt_ms(v, integer_api=False):
    """User-facing latency text. integer_api=True for old v2 data (whole-ms API values only)."""
    if v is None:
        return "-"
    if integer_api and v < 1:
        return "<1 ms"
    if v < 1:
        return "%.2f ms" % v
    if v < 10:
        return "%.1f ms" % v
    return "%d ms" % round(v)


class _PB_IPFORWARDROW(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ("dest", "mask", "policy", "next_hop", "if_index", "type", "proto",
                                                "age", "next_hop_as", "m1", "m2", "m3", "m4", "m5")]


@_pb_safe(dict)
def probe_default_route(target="1.1.1.1"):
    """{gateway, if_index} of the route Windows really uses for the internet (GetBestRoute; honors interface
    metrics, so a connected VPN shows up instead of the LAN gateway)."""
    if not _PB_LIVE:
        return {"gateway": "192.168.1.1", "if_index": 12}
    row = _PB_IPFORWARDROW()
    iph = ctypes.WinDLL("iphlpapi")
    iph.GetBestRoute.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(_PB_IPFORWARDROW)]
    iph.GetBestRoute.restype = ctypes.c_uint32
    if iph.GetBestRoute(struct.unpack("<I", socket.inet_aton(target))[0], 0, ctypes.byref(row)) != 0:
        return {}
    gw = socket.inet_ntoa(struct.pack("<I", row.next_hop)) if row.next_hop else None
    return {"gateway": gw, "if_index": int(row.if_index)}


def gateway_ip():
    """IPv4 default gateway used for the internet, or None."""
    return (probe_default_route() or {}).get("gateway")


_PB_NET_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$out = @(Get-NetAdapter | Where-Object { "$($_.Status)" -eq 'Up' } | ForEach-Object {
  $a = $_; $adv = [ordered]@{}
  Get-NetAdapterAdvancedProperty -Name $a.Name -ErrorAction SilentlyContinue | Where-Object { $_.RegistryKeyword } |
    ForEach-Object { $adv[$_.RegistryKeyword] = "$(@($_.RegistryValue) -join ',')" }
  [ordered]@{ name = "$($a.Name)"; desc = "$($a.InterfaceDescription)"; if_index = [int]$a.ifIndex; speed = "$($a.LinkSpeed)";
              bps = [int64]$a.ReceiveLinkSpeed; medium = "$($a.PhysicalMediaType)"; virtual = [bool]$a.Virtual;
              driver = "$($a.DriverVersionString)"; adv = $adv } })
ConvertTo-Json -InputObject $out -Compress -Depth 4
"""
_PB_ADV_KEEP = re.compile(r"EEE|Green|PowerSaving|Interrupt|ITR|FlowControl|SpeedDuplex|Jumbo|RSS|Buffers|Lso|Wake|"
                          r"PME|Offload|Gigabit|PowerDown", re.I)
_PB_VPN_ADAPTER = re.compile(r"\b(tap|wintun|wireguard|vpn|sophos|openvpn|windscribe|fortinet|anyconnect|x-vpn|"
                             r"tunnel)\b", re.I)


def _pb_adapter_kind(a):
    desc = "%s %s" % (a.get("name", ""), a.get("desc", ""))
    if _PB_VPN_ADAPTER.search(desc):
        return "vpn"
    if a.get("virtual") or re.search(r"hyper-v|vethernet|wsl|virtualbox|vmware", desc, re.I):
        return "virtual"
    if "802.11" in str(a.get("medium") or "") or re.search(r"wi-?fi|wireless|wlan", desc, re.I):
        return "wifi"
    return "ethernet"


@_pb_safe(list)
def net_adapters():
    """Up adapters: [{name, desc, if_index, speed, medium, kind, is_default, adv:{RegistryKeyword: value}}]
    (adv keeps the latency-relevant keywords: EEE / Green Ethernet / interrupt moderation / flow control...)."""
    if not _PB_LIVE:
        return copy.deepcopy(_PB_DEMO_ADAPTERS)
    best = (probe_default_route() or {}).get("if_index")
    out = []
    for a in _pb_as_list(ps_json(_PB_NET_PS, timeout=60)):
        if not isinstance(a, dict):
            continue
        adv = a.get("adv") if isinstance(a.get("adv"), dict) else {}
        a["adv"] = dict((k, v) for k, v in adv.items() if _PB_ADV_KEEP.search(k))
        a["kind"] = _pb_adapter_kind(a)
        a["is_default"] = best is not None and _pb_int(a.get("if_index")) == best
        out.append(a)
    out.sort(key=lambda a: (not a["is_default"], a.get("name", "")))
    return out


@_pb_safe(None)
def wifi_info():
    """Connected Wi-Fi {signal, radio, band, channel, rx_mbps, ssid} ; None on Ethernet ; {"location_blocked": True,
    hint} when Windows 11 24H2+ hides Wi-Fi details without Location permission."""
    if not _PB_LIVE:
        return None                                          # his laptop is wired (Realtek Gaming GbE)
    rc, out, _err = run([sys_exe("netsh.exe"), "wlan", "show", "interfaces"], timeout=10)
    out = out or ""
    if not re.search(r"^\s*SSID\s*:", out, re.M):
        if re.search(r"location|localiza|ms-settings:privacy-location", out, re.I):
            return {"location_blocked": True,
                    "hint": L("Windows hides Wi-Fi details until Location is allowed: Settings > Privacy & security > "
                              "Location.", "O Windows esconde os detalhes do Wi-Fi até liberar a Localização: "
                              "Configurações > Privacidade e segurança > Localização.")}
        return None
    info = {}
    m = re.search(r"(\d{1,3})\s*%", out)
    info["signal"] = int(m.group(1)) if m else None
    m = re.search(r"802\.11\s?([a-z]{1,2})\b", out, re.I)
    info["radio"] = m.group(1).lower() if m else None
    m = re.search(r"\b(2[.,]4|5|6)\s*GHz", out, re.I)
    info["band"] = m.group(1).replace(",", ".") if m else None
    m = re.search(r"(?:Channel|Canal)\s*:\s*(\d+)", out, re.I)
    info["channel"] = int(m.group(1)) if m else None
    if info["band"] is None and info["channel"]:
        info["band"] = "2.4" if info["channel"] <= 14 else "5"
    m = re.search(r"\(Mbps\)\s*:\s*([\d.,]+)", out)
    info["rx_mbps"] = safe_float(m.group(1)) if m else None
    m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
    info["ssid"] = m.group(1).strip() if m else ""
    return info


# ---------------------------------------------------------------------------
# Storage: volumes (no psutil), physical disks + reliability counters, NVMe SMART fallback, battery report
# ---------------------------------------------------------------------------

_PB_DISK_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$r = [ordered]@{ errors = @() }
try { $r.pd = @(Get-PhysicalDisk -ErrorAction Stop | ForEach-Object { [ordered]@{ id = "$($_.DeviceId)"; name = "$($_.FriendlyName)";
  media = "$($_.MediaType)"; bus = "$($_.BusType)"; health = "$($_.HealthStatus)"; size = [int64]$_.Size } }) } catch { $r.errors += "pd: $($_.Exception.Message)" }
try { $r.rc = @(Get-PhysicalDisk -ErrorAction Stop | Get-StorageReliabilityCounter -ErrorAction Stop | ForEach-Object { [ordered]@{ id = "$($_.DeviceId)";
  temp = $_.Temperature; tmax = $_.TemperatureMax; wear = $_.Wear; rerr = $_.ReadErrorsUncorrected; rtot = $_.ReadErrorsTotal;
  werr = $_.WriteErrorsUncorrected; hours = $_.PowerOnHours } }) } catch { $r.errors += "rc: $($_.Exception.Message)" }
try { $r.part = @(Get-Partition -ErrorAction Stop | Where-Object DriveLetter | ForEach-Object { [ordered]@{ l = "$($_.DriveLetter)"; disk = [int]$_.DiskNumber } }) } catch {}
$r | ConvertTo-Json -Compress -Depth 4
"""


def _pb_nvme_health(disk_number):
    """NVMe SMART/Health log (IOCTL_STORAGE_QUERY_PROPERTY, StorageDeviceProtocolSpecificProperty, log 0x02).
    Admin. -> {critical_warning, temp_c, spare_pct, percent_used, power_on_hours, unsafe_shutdowns, media_errors...}"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                ctypes.c_uint32, ctypes.c_void_p]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.DeviceIoControl.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                    ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    k32.DeviceIoControl.restype = ctypes.c_int32
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.CreateFileW(r"\\.\PhysicalDrive%d" % int(disk_number), 0xC0000000, 0x3, None, 3, 0, None)
    if not h or h == ctypes.c_void_p(-1).value:
        return {"error": "open failed %d" % ctypes.get_last_error()}
    try:
        buf = (ctypes.c_ubyte * (8 + 40 + 512))()
        # STORAGE_PROPERTY_QUERY {PropertyId 50, QueryType 0} + STORAGE_PROTOCOL_SPECIFIC_DATA {ProtocolType 3 NVMe,
        # DataType 2 log page, RequestValue 0x02 SMART, SubValue 0, Offset 40, Length 512, 0, 0, 0, 0}
        ctypes.memmove(buf, (ctypes.c_uint32 * 12)(50, 0, 3, 2, 0x02, 0, 40, 512, 0, 0, 0, 0), 48)
        ret = ctypes.c_uint32(0)
        if not k32.DeviceIoControl(h, 0x002D1400, buf, len(buf), buf, len(buf), ctypes.byref(ret), None):
            return {"error": "ioctl failed %d" % ctypes.get_last_error()}
        raw = bytes(buf)
        off = 8 + struct.unpack_from("<I", raw, 24)[0]      # descriptor header (8) + ProtocolDataOffset
        lg = raw[off:off + 512]
        if len(lg) < 200:
            return {"error": "short log"}

        def u128(a):
            return int.from_bytes(lg[a:a + 16], "little")
        return {"critical_warning": lg[0], "temp_c": int.from_bytes(lg[1:3], "little") - 273, "spare_pct": lg[3],
                "spare_threshold_pct": lg[4], "percent_used": lg[5],
                "written_tb": round(u128(48) * 512000 / 1e12, 2), "power_on_hours": u128(128),
                "unsafe_shutdowns": u128(144), "media_errors": u128(160),
                "warn_temp_min": int.from_bytes(lg[192:196], "little"),
                "crit_temp_min": int.from_bytes(lg[196:200], "little")}
    finally:
        k32.CloseHandle(h)


def _pb_volumes():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetLogicalDrives.restype = ctypes.c_uint32
    k32.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    k32.GetDriveTypeW.restype = ctypes.c_uint32
    k32.GetVolumeInformationW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    k32.GetVolumeInformationW.restype = ctypes.c_int32
    old = ctypes.c_uint32(0)
    try:
        k32.SetThreadErrorMode(1, ctypes.byref(old))        # no "insert a disk" dialogs for empty card readers
    except Exception:
        pass
    out = []
    try:
        mask = k32.GetLogicalDrives()
        for i in range(26):
            if not mask & (1 << i):
                continue
            root = "%s:\\" % chr(65 + i)
            t = k32.GetDriveTypeW(root)
            if t not in (2, 3, 6):                         # removable, fixed, ramdisk
                continue
            label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(64)
            if not k32.GetVolumeInformationW(root, label, 261, None, None, None, fs, 64):
                continue
            try:
                u = shutil.disk_usage(root)
            except OSError:
                continue
            out.append({"letter": root[0], "mount": root, "label": label.value, "fstype": fs.value,
                        "drive_type": {2: "removable", 3: "fixed", 6: "ramdisk"}[t], "total": u.total, "used": u.used,
                        "free": u.free, "pct": round(100.0 * u.used / u.total, 1) if u.total else 0.0})
    finally:
        try:
            k32.SetThreadErrorMode(old.value, None)
        except Exception:
            pass
    return out


@_pb_safe(list)
def drives_info(force=False):
    """[{letter, total, free, used, pct, fstype, media, bus, model, health, temp_c, wear_pct, read_errors,
    power_on_hours, media_errors, disk, system, smart_source, needs_admin}]. Health from Get-PhysicalDisk +
    reliability counters (elevated), NVMe SMART log as fallback for temperature / wear."""
    if not _PB_LIVE:
        return copy.deepcopy(_PB_DEMO_DRIVES)
    vols = _pb_volumes()
    phys = _pb_cached("disks_ps", 120, lambda: ps_json(_PB_DISK_PS, timeout=90) or {}, force=force)
    pd = dict((str(d.get("id")), d) for d in _pb_as_list(phys.get("pd")) if isinstance(d, dict))
    rc = dict((str(d.get("id")), d) for d in _pb_as_list(phys.get("rc")) if isinstance(d, dict))
    part = dict((str(p.get("l")).upper(), _pb_int(p.get("disk"))) for p in _pb_as_list(phys.get("part"))
                if isinstance(p, dict) and p.get("l"))
    admin = False
    try:
        admin = bool(is_admin())
    except Exception:
        pass
    nvme_cache = {}
    sysl = _pb_sysdrive()[:1].upper()
    for v in vols:
        dn = part.get(v["letter"])
        d, r = pd.get(str(dn), {}), rc.get(str(dn), {})
        v.update({"disk": dn, "system": v["letter"] == sysl, "media": d.get("media") or None,
                  "bus": d.get("bus") or None, "model": d.get("name") or None, "health": d.get("health") or None,
                  "temp_c": _pb_int(r.get("temp")) or None, "temp_max_c": _pb_int(r.get("tmax")) or None,
                  "wear_pct": _pb_int(r.get("wear")), "read_errors": _pb_int(r.get("rerr")),
                  "write_errors": _pb_int(r.get("werr")), "power_on_hours": _pb_int(r.get("hours")),
                  "smart_source": "storage" if r else None, "needs_admin": not admin and not r})
        if dn is not None and str(v["bus"] or "").upper() == "NVME" and admin and \
                (v["temp_c"] is None or v["wear_pct"] is None):
            if dn not in nvme_cache:
                nvme_cache[dn] = _pb_nvme_health(dn)
            nv = nvme_cache[dn]
            if "error" not in nv:
                v["temp_c"] = v["temp_c"] or nv["temp_c"]
                v["wear_pct"] = v["wear_pct"] if v["wear_pct"] is not None else nv["percent_used"]
                v["power_on_hours"] = v["power_on_hours"] or nv["power_on_hours"]
                v.update({"media_errors": nv["media_errors"], "unsafe_shutdowns": nv["unsafe_shutdowns"],
                          "spare_pct": nv["spare_pct"], "critical_warning": nv["critical_warning"],
                          "smart_source": "nvme"})
            else:
                v["smart_error"] = nv["error"]
    if phys.get("errors"):
        for v in vols:
            v["probe_errors"] = phys["errors"]
    return vols


@_pb_safe(list)
def probe_battery_health():
    """[{design, full, cycles, health_pct}] from `powercfg /batteryreport /xml` (mWh). [] on desktops."""
    if not _PB_LIVE:
        return [{"design": 83000, "full": 76100, "cycles": 118, "health_pct": 91.7}]
    import xml.etree.ElementTree as _pb_et
    path = os.path.join(PATHS["cache"], "battery_report.xml")
    run([sys_exe("powercfg.exe"), "/batteryreport", "/xml", "/output", path], timeout=60)
    try:
        root = _pb_et.parse(path).getroot()
    except (OSError, _pb_et.ParseError):
        return []
    tag = lambda e: e.tag.rsplit("}", 1)[-1]
    out = []
    for b in (e for e in root.iter() if tag(e) == "Battery"):
        f = dict((tag(c), (c.text or "").strip()) for c in b)
        dc, fcc = _pb_int(f.get("DesignCapacity"), 0), _pb_int(f.get("FullChargeCapacity"), 0)
        out.append({"design": dc, "full": fcc, "cycles": _pb_int(f.get("CycleCount"), 0) or None,
                    "health_pct": round(100.0 * fcc / dc, 1) if dc else None})
    return out


# ---------------------------------------------------------------------------
# Antivirus: Security Center registrations (productState), Defender status, AV-class minifilters
# ---------------------------------------------------------------------------

def probe_av_decode(state):
    """WSC productState -> {provider, state: on|off|snoozed|expired, enabled, windows_owned, uptodate}.
    enabled = (state & 0xF000) == 0x1000 ; signatures out of date when (state & 0xF0) == 0x10."""
    s = _pb_int(state, 0) or 0
    st = s & 0xF000
    return {"provider": (s >> 16) & 0xFF, "state": {0: "off", 0x1000: "on", 0x2000: "snoozed", 0x3000: "expired"}
            .get(st, "unknown"), "enabled": st == 0x1000, "windows_owned": (s & 0x0F00) == 0x0100,
            "uptodate": (s & 0x00F0) == 0}


_PB_AV_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$r = [ordered]@{}
try { $r.sc = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop | ForEach-Object {
  [ordered]@{ name = "$($_.displayName)"; state = [int64]$_.productState; exe = "$($_.pathToSignedProductExe)"; rep = "$($_.pathToSignedReportingExe)"; ts = "$($_.timestamp)" } }) } catch { $r.sc_err = "$($_.Exception.Message)" }
try { $m = Get-MpComputerStatus -ErrorAction Stop
  $r.mp = [ordered]@{ mode = "$($m.AMRunningMode)"; av = [bool]$m.AntivirusEnabled; rtp = [bool]$m.RealTimeProtectionEnabled;
                      tamper = [bool]$m.IsTamperProtected; ver = "$($m.AMProductVersion)"; sig_age = [int]$m.AntivirusSignatureAge } } catch { $r.mp_err = "$($_.Exception.Message)" }
$r | ConvertTo-Json -Compress -Depth 4
"""
_PB_DEFENDER_RE = re.compile(r"\b(windows|microsoft) defender\b|windowsdefender:", re.I)


def _pb_av_build(d, programs):
    out = []
    for p in _pb_as_list(d.get("sc")):
        if not isinstance(p, dict):
            continue
        dec = probe_av_decode(p.get("state"))
        name = p.get("name") or "?"
        exe = os.path.expandvars(p.get("exe") or "")
        defender = bool(_PB_DEFENDER_RE.search(name) or _PB_DEFENDER_RE.search(exe))
        stale = False
        if not defender and exe and re.match(r"^[A-Za-z]:\\", exe):
            stale = not os.path.exists(exe)
        out.append({"name": name, "enabled": dec["enabled"], "uptodate": dec["uptodate"], "defender": defender,
                    "third_party": not defender, "state": dec["state"], "product_state": _pb_int(p.get("state")),
                    "path": exe or None, "registered": True, "stale": stale, "leftover": stale, "source": "wsc"})
    mp = d.get("mp") if isinstance(d.get("mp"), dict) else None
    if mp:
        dfd = next((a for a in out if a["defender"]), None)
        if dfd is None:
            dfd = {"name": "Microsoft Defender Antivirus", "enabled": bool(mp.get("rtp")), "uptodate": None,
                   "defender": True, "third_party": False, "state": "on" if mp.get("rtp") else "off",
                   "product_state": None, "path": None, "registered": False, "stale": False, "leftover": False,
                   "source": "mpstatus"}
            out.append(dfd)
        dfd.update({"running_mode": mp.get("mode") or None, "realtime": mp.get("rtp"), "tamper": mp.get("tamper"),
                    "engine": mp.get("ver") or None, "sig_age_days": _pb_int(mp.get("sig_age"))})
        if mp.get("rtp") is False:
            dfd["enabled"] = False
    registered = " ".join(a["name"].lower() for a in out)
    for prog in programs or []:
        if prog.get("av_product"):
            vendor = prog["name"].split()[0].lower()
            if vendor not in registered:
                out.append({"name": prog["name"], "enabled": False, "uptodate": None, "defender": False,
                            "third_party": True, "state": "not_registered", "product_state": None,
                            "path": prog.get("location") or None, "registered": False, "stale": False,
                            "leftover": True, "source": "programs"})
    return out


@_pb_safe(list)
def av_products():
    """[{name, enabled, uptodate, defender, third_party, leftover, stale, state, product_state, registered,
    running_mode, realtime, ...}] from root\\SecurityCenter2 (productState decoded, never name matching),
    Get-MpComputerStatus, and installed real-AV programs without a registration (leftover). VPN clients such as
    Sophos Connect are never reported as antivirus."""
    if not _PB_LIVE:
        return _pb_av_build(copy.deepcopy(_PB_DEMO_AV), programs_list())
    return _pb_av_build(ps_json(_PB_AV_PS, timeout=60) or {}, programs_list())


_PB_FLT_VENDORS = {"wdfilter": "Microsoft Defender", "gzflt": "Bitdefender", "bdfsfltr": "Bitdefender",
                   "bdfm": "Bitdefender", "trufos": "Bitdefender", "atc": "Bitdefender", "avc3": "Bitdefender",
                   "avckf": "Bitdefender", "gemma": "Bitdefender", "hbflt": "Bitdefender", "vlflt": "Bitdefender",
                   "bdsvm": "Bitdefender", "bddevflt": "Bitdefender", "ignis": "Bitdefender",
                   "mfehidk": "McAfee", "mfencoas": "McAfee", "epdrv": "McAfee", "swin": "McAfee", "mfesec": "McAfee",
                   "sophosed": "Sophos"}


@_pb_safe(list)
def probe_av_filters():
    """Loaded minifilters from `fltmc filters` (admin): [{name, instances, altitude, av_class, vendor}].
    AV-class = altitude 320000-329999 (FSFilter Anti-Virus). Two vendors there = double scanning."""
    if not _PB_LIVE:
        return [{"name": "WdFilter", "instances": 5, "altitude": 328010.0, "av_class": True,
                 "vendor": "Microsoft Defender"},
                {"name": "bindflt", "instances": 1, "altitude": 409800.0, "av_class": False, "vendor": None},
                {"name": "FileInfo", "instances": 5, "altitude": 40500.0, "av_class": False, "vendor": None}]
    rc, out, _err = run([sys_exe("fltmc.exe"), "filters"], timeout=20)
    rows = []
    for line in (out or "").splitlines():
        m = re.match(r"^\s*(\S+)\s+(\d+)\s+(\d+(?:\.\d+)?)\s+(\d+)\s*$", line)
        if m:
            alt = float(m.group(3))
            rows.append({"name": m.group(1), "instances": int(m.group(2)), "altitude": alt,
                         "av_class": 320000 <= alt < 330000, "vendor": _PB_FLT_VENDORS.get(m.group(1).lower())})
    return rows


# ---------------------------------------------------------------------------
# Event log signals: ONE Get-WinEvent pass (FilterXml, provider names not validated so a missing provider
# never breaks the query), counts + last date per signal
# ---------------------------------------------------------------------------

_PB_EV_SIGNALS = [
    ("whea", "System", "Microsoft-Windows-WHEA-Logger", None),
    ("kp41", "System", "Microsoft-Windows-Kernel-Power", (41,)),
    ("dirty_shutdown", "System", "EventLog", (6008,)),
    ("bugcheck", "System", "Microsoft-Windows-WER-SystemErrorReporting", (1001,)),
    ("tdr", "System", "Display", (4101,)),
    ("nvlddmkm", "System", "nvlddmkm", None),
    ("disk", "System", "disk", (7, 11, 51, 153)),
    ("nvme", "System", "stornvme", (11, 129)),
    ("ntfs", "System", "Microsoft-Windows-Ntfs", (55, 98)),
    ("cpu_limit", "System", "Microsoft-Windows-Kernel-Processor-Power", (37,)),
    ("secureboot", "System", "Microsoft-Windows-TPM-WMI", (1795, 1796, 1801)),
    ("app_crash", "Application", "Application Error", (1000,)),
]


def _pb_ev_xml(days):
    t = "TimeCreated[timediff(@SystemTime) &lt;= %d]" % (int(days) * 86400000)
    queries = []
    for qi, log_name in enumerate(("System", "Application")):
        sels = []
        for _sid, lg, prov, ids in _PB_EV_SIGNALS:
            if lg != log_name:
                continue
            idq = (" and (%s)" % " or ".join("EventID=%d" % i for i in ids)) if ids else ""
            sels.append('<Select Path="%s">*[System[Provider[@Name=\'%s\']%s and %s]]</Select>' % (lg, prov, idq, t))
        queries.append('<Query Id="%d" Path="%s">%s</Query>' % (qi, log_name, "".join(sels)))
    return "<QueryList>%s</QueryList>" % "".join(queries)


_PB_EV_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$r = [ordered]@{ ok = $true; groups = @(); kp41 = @(); crashes = @() }
$ev = @()
try { $ev = @(Get-WinEvent -FilterXml ([xml]$env:VOLT_ARG_XML) -MaxEvents 3000 -ErrorAction Stop) }
catch { if ("$($_.FullyQualifiedErrorId)" -notlike 'NoMatchingEventsFound*') { $r.ok = $false; $r.err = "$($_.Exception.Message)" } }
$r.n = $ev.Count
$r.groups = @($ev | Group-Object { "$($_.ProviderName)|$($_.Id)|$($_.Level)" } | ForEach-Object {
  $f = $_.Group | Sort-Object TimeCreated -Descending | Select-Object -First 1
  [ordered]@{ p = "$($f.ProviderName)"; id = [int]$f.Id; lv = [int]$f.Level; n = $_.Count; last = $f.TimeCreated.ToUniversalTime().ToString('o') } })
$r.kp41 = @($ev | Where-Object { $_.ProviderName -eq 'Microsoft-Windows-Kernel-Power' -and $_.Id -eq 41 } | Select-Object -First 10 | ForEach-Object {
  $h = @{}; foreach ($x in ([xml]$_.ToXml()).Event.EventData.Data) { if ($x.Name) { $h[$x.Name] = $x.'#text' } }
  [ordered]@{ t = $_.TimeCreated.ToUniversalTime().ToString('o'); code = "$($h['BugcheckCode'])"; btn = "$($h['PowerButtonTimestamp'])"; sleep = "$($h['SleepInProgress'])" } })
$r.crashes = @($ev | Where-Object { $_.ProviderName -eq 'Application Error' -and $_.Id -eq 1000 } | ForEach-Object { "$($_.Properties[0].Value)" } |
  Group-Object | Sort-Object Count -Descending | Select-Object -First 10 | ForEach-Object { [ordered]@{ app = $_.Name; n = $_.Count } })
$r | ConvertTo-Json -Compress -Depth 5
"""


def _pb_ev_build(d, days):
    out = {"days": days, "ok": bool(d.get("ok", False)), "error": d.get("err"), "total": _pb_int(d.get("n"), 0)}
    for sid, _lg, prov, ids in _PB_EV_SIGNALS:
        sig = {"n": 0, "last": None, "ids": {}, "levels": {}}
        for g in _pb_as_list(d.get("groups")):
            if not isinstance(g, dict) or str(g.get("p")).lower() != prov.lower():
                continue
            gid, n = _pb_int(g.get("id"), 0), _pb_int(g.get("n"), 0)
            if ids and gid not in ids:
                continue
            sig["n"] += n
            sig["ids"][str(gid)] = sig["ids"].get(str(gid), 0) + n
            lv = str(_pb_int(g.get("lv"), 0))
            sig["levels"][lv] = sig["levels"].get(lv, 0) + n
            if g.get("last") and (sig["last"] is None or g["last"] > sig["last"]):
                sig["last"] = g["last"]
        out[sid] = sig
    w = out["whea"]
    w["fatal"] = w["levels"].get("1", 0) + w["levels"].get("2", 0)
    w["corrected"] = w["levels"].get("3", 0) + w["levels"].get("4", 0)
    evs = []
    for k in _pb_as_list(d.get("kp41")):
        if isinstance(k, dict):
            code = _pb_int(k.get("code"), 0) or 0
            btn = str(k.get("btn") or "0")
            evs.append({"t": k.get("t"), "bugcheck": code, "bugcheck_hex": "0x%X" % code if code else None,
                        "forced_off": code == 0 and btn not in ("", "0"), "sleep": str(k.get("sleep") or "0") != "0"})
    out["kp41"]["events"] = evs
    out["app_crashes"] = [{"app": c.get("app"), "n": _pb_int(c.get("n"), 0)} for c in _pb_as_list(d.get("crashes"))
                          if isinstance(c, dict)]
    return out


@_pb_safe(lambda: {"ok": False, "error": "probe failed"})
def event_signals(days=30):
    """{days, ok, total, whea:{n, last, ids, levels, fatal, corrected}, kp41:{..., events:[{bugcheck, forced_off}]},
    dirty_shutdown, bugcheck, tdr, nvlddmkm, disk, nvme, ntfs, cpu_limit, secureboot, app_crash, app_crashes:[...]}.
    System + Application logs, readable without admin. last = ISO UTC."""
    days = int(clamp(int(days), 1, 365))
    if not _PB_LIVE:
        return _pb_ev_build(copy.deepcopy(_PB_DEMO_EVENTS), days)
    d = ps_json(_PB_EV_PS, timeout=120, env=_pb_env(xml=_pb_ev_xml(days))) or {"ok": False, "err": "no output"}
    return _pb_ev_build(d, days)


# ---------------------------------------------------------------------------
# Leftovers of old tweak guides (NO-verdict items): detect and describe how to restore the Windows default
# ---------------------------------------------------------------------------

_PB_BCD_ITEMS = [
    ("useplatformclock", L("Forced platform clock (bcdedit useplatformclock)",
                           "Relógio de plataforma forçado (bcdedit useplatformclock)"),
     L("Old tweak. Makes every timer read slower in games. Windows default is to leave it unset.",
       "Ajuste antigo. Deixa cada leitura de tempo mais lenta nos jogos. O padrão do Windows é não ter esse valor.")),
    ("disabledynamictick", L("Dynamic tick disabled (bcdedit disabledynamictick)",
                             "Dynamic tick desligado (bcdedit disabledynamictick)"),
     L("Debug-only setting from old guides. Costs battery and heat, no FPS gain.",
       "Configuração só para depuração, de guias antigos. Gasta bateria e esquenta, sem ganho de FPS.")),
    ("useplatformtick", L("Platform tick forced (bcdedit useplatformtick)",
                          "Tick de plataforma forçado (bcdedit useplatformtick)"),
     L("Debug-only setting from old guides. No measured gain.",
       "Configuração só para depuração, de guias antigos. Sem ganho medido.")),
    ("tscsyncpolicy", L("TSC sync policy forced (bcdedit tscsyncpolicy)",
                        "Política de sincronização do TSC forçada (bcdedit tscsyncpolicy)"),
     L("Windows uses its own default policy; forcing one is meant for debugging.",
       "O Windows usa a própria política padrão; forçar uma é coisa de depuração.")),
]

_PB_REG_LEFTOVERS = [
    # id, hive, path, name, default (None = absent), found_when, label, why
    ("win32_priority_separation", "HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation",
     2, "ne",
     L("CPU time-slice setting changed (Win32PrioritySeparation)", "Divisão de tempo da CPU alterada (Win32PrioritySeparation)"),
     L("Windows default is 2. Other values can starve background apps such as voice chat, with no measured gain.",
       "O padrão do Windows é 2. Outros valores podem prejudicar apps em segundo plano, como chat de voz, sem ganho medido.")),
    ("system_responsiveness", "HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
     "SystemResponsiveness", 20, "ne",
     L("Multimedia reservation changed (SystemResponsiveness)", "Reserva multimídia alterada (SystemResponsiveness)"),
     L("Windows default is 20. Values below 10 are ignored anyway; it only affects apps registered with MMCSS.",
       "O padrão do Windows é 20. Valores abaixo de 10 são ignorados; só afeta apps registrados no MMCSS.")),
    ("network_throttling_index", "HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
     "NetworkThrottlingIndex", 10, "ne",
     L("Network throttling changed (NetworkThrottlingIndex)", "Limitação de rede alterada (NetworkThrottlingIndex)"),
     L("Windows default is 10. Turning it off raised network driver latency in measurements; game traffic is far "
       "below the limit.", "O padrão do Windows é 10. Desligar aumentou a latência do driver de rede em medições; o "
       "tráfego de jogo fica muito abaixo do limite.")),
    ("feature_settings_override", "HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management",
     "FeatureSettingsOverride", None, "mitigations",
     L("CPU security mitigations disabled (FeatureSettingsOverride)",
       "Proteções de segurança da CPU desligadas (FeatureSettingsOverride)"),
     L("Turns off Spectre/Meltdown protections. FACEIT requires them and newer CPUs gain little or nothing.",
       "Desliga as proteções contra Spectre/Meltdown. O FACEIT exige essas proteções e CPUs novas ganham pouco ou nada.")),
    ("overlay_test_mode", "HKLM", r"SOFTWARE\Microsoft\Windows\Dwm", "OverlayTestMode", None, "exists",
     L("Multiplane overlay disabled (OverlayTestMode)", "Overlay multiplano desligado (OverlayTestMode)"),
     L("Troubleshooting setting. It can push borderless games into a slower presentation path.",
       "Ajuste de solução de problemas. Pode levar jogos em janela sem borda para um modo de exibição mais lento.")),
    ("disable_overlays", "HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "DisableOverlays", None, "nonzero",
     L("Multiplane overlay disabled (DisableOverlays)", "Overlay multiplano desligado (DisableOverlays)"),
     L("Troubleshooting setting. It can break variable refresh and slow down borderless games.",
       "Ajuste de solução de problemas. Pode quebrar a taxa variável e deixar jogos sem borda mais lentos.")),
    ("global_timer_resolution", "HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel",
     "GlobalTimerResolutionRequests", None, "nonzero",
     L("Global timer resolution enabled (GlobalTimerResolutionRequests)",
       "Resolução de timer global ativada (GlobalTimerResolutionRequests)"),
     L("Only useful together with a running timer helper. If VOLT did not set it, it is a leftover from an old tweak.",
       "Só faz sentido junto com um ajudante de timer rodando. Se não foi o VOLT que ativou, é sobra de um ajuste antigo.")),
]


@_pb_safe(list)
def leftovers_scan():
    """[{id, found, value, default, label:L, why:L, restore:{kind, ...}, evidence, error}] for settings old tweak
    guides leave behind (bcdedit timers, Win32PrioritySeparation, SystemResponsiveness, NetworkThrottlingIndex,
    FeatureSettingsOverride, OverlayTestMode, DisableOverlays, SysMain disabled, GlobalTimerResolutionRequests).
    found None = could not read (e.g. bcdedit without admin). VOLT never applies these; it offers the default."""
    out = []
    # bcdedit {current}
    bcd_vals, bcd_err = {}, None
    if _PB_LIVE:
        rc, txt, err = run([sys_exe("bcdedit.exe"), "/enum", "{current}"], timeout=15)
        if rc == 0 and txt:
            for m in re.finditer(r"^\s*(useplatformclock|disabledynamictick|useplatformtick|tscsyncpolicy)\s+(\S.*?)\s*$",
                                 txt, re.I | re.M):
                bcd_vals[m.group(1).lower()] = m.group(2)
        else:
            bcd_err = "bcdedit rc %s: %s" % (rc, (err or txt or "").strip()[:160])
    else:
        bcd_vals = dict(_PB_DEMO_LEFTOVERS.get("bcd", {}))
    for name, label, why in _PB_BCD_ITEMS:
        val = bcd_vals.get(name)
        out.append({"id": "bcd_" + name, "found": None if bcd_err else val is not None, "value": val, "default": None,
                    "label": label, "why": why, "admin": True, "error": bcd_err,
                    "restore": {"kind": "bcd", "action": "deletevalue", "name": name},
                    "evidence": "bcdedit /enum {current}: %s = %s" % (name, val if val is not None else "(not set)")})
    # registry
    for lid, hive, path, name, default, rule, label, why in _PB_REG_LEFTOVERS:
        if _PB_LIVE:
            exists, value = _pb_reg_get(hive, path, name)
        else:
            dv = _PB_DEMO_LEFTOVERS.get("reg", {}).get(name, _PB_ABSENT)
            exists, value = (dv is not _PB_ABSENT), (None if dv is _PB_ABSENT else dv)
        v = _pb_int(value)
        if rule == "ne":
            found = exists and v is not None and v != default
        elif rule == "exists":
            found = exists
        elif rule == "nonzero":
            found = exists and bool(v)
        else:                                               # mitigations: low 2 bits disable Spectre v2 / Meltdown
            found = exists and v is not None and (v & 3) != 0
        if default is None:
            restore = {"kind": "reg", "action": "delete", "hive": hive, "path": path, "name": name}
            if lid == "feature_settings_override":
                restore["also_delete"] = ["FeatureSettingsOverrideMask"]
        else:
            restore = {"kind": "reg", "action": "set", "hive": hive, "path": path, "name": name, "value": default,
                       "type": "dword"}
        item = {"id": lid, "found": found, "value": value if exists else None, "default": default, "label": label,
                "why": why, "admin": True, "error": None, "restore": restore,
                "evidence": "%s\\%s\\%s = %s" % (hive, path, name, value if exists else "(absent)")}
        if lid == "win32_priority_separation" and v == 0x26:
            item["note"] = L("0x26 behaves like the default on current Windows; restoring 2 is just cleanup.",
                             "0x26 se comporta como o padrão no Windows atual; voltar para 2 é só limpeza.")
        if lid == "global_timer_resolution":
            item["volt_may_own"] = True
        out.append(item)
    # SysMain
    if _PB_LIVE:
        si = service_info("SysMain") or {}
    else:
        si = {"exists": True, "start": _PB_DEMO_LEFTOVERS.get("sysmain_start", "automatic")}
    start = si.get("start")
    out.append({"id": "sysmain_disabled", "found": (start == "disabled") if si.get("exists", True) and start else None,
                "value": start, "default": "automatic",
                "label": L("SysMain (Superfetch) disabled", "SysMain (Superfetch) desativado"),
                "why": L("No FPS gain on an NVMe SSD; apps just open slower the first time.",
                         "Sem ganho de FPS em SSD NVMe; os apps só abrem mais devagar na primeira vez."),
                "admin": True, "error": None, "restore": {"kind": "service", "name": "SysMain", "start": "automatic"},
                "evidence": "service SysMain start = %s" % start})
    return out


# ---------------------------------------------------------------------------
# Demo data (his laptop: HP OMEN 16, i7-13620H, RTX 4060 Laptop, KIOXIA 1 TB, wired Realtek, scan 2026-09-30)
# ---------------------------------------------------------------------------

_PB_DEMO_PERF = {"cpu_util": 30.5, "cpu_eff_mhz": 1785, "cpu_eff_max_mhz": 3410, "cpu_eff_mhz_p": 1960,
                 "cpu_eff_mhz_e": 1420, "p_threads": 12, "p_cores": 6, "e_cores": 4, "perf_limit_pct": 100.0,
                 "perf_limit_flags": 0, "dpc_pct": 1.07, "irq_pct": 1.07, "dpc_max_cpu_pct": 3.9,
                 "dpc_max_cpu": "0,0", "irq_max_cpu_pct": 4.4, "irq_max_cpu": "0,0", "demo": True}

_PB_DEMO_BACKGROUND = {
    "cpu_total": 30.1, "ram_pct": 54.9, "ram_avail_gb": 17.9, "ram_total_gb": 39.7, "commit_pct": 48.2,
    "n_processes": 287, "source": "demo",
    "top_cpu": [{"name": "OneDrive.exe", "pid": 16592, "cpu": 5.6, "mem_mb": 771},
                {"name": "OfficeClickToRun.exe", "pid": 35416, "cpu": 5.6, "mem_mb": 96},
                {"name": "svchost.exe", "pid": 6328, "cpu": 5.5, "mem_mb": 64},
                {"name": "OneDrive.Sync.Service.exe", "pid": 4284, "cpu": 3.4, "mem_mb": 850},
                {"name": "IntelGraphicsSoftware.exe", "pid": 19544, "cpu": 0.6, "mem_mb": 42},
                {"name": "MsMpEng.exe", "pid": 6756, "cpu": 0.4, "mem_mb": 461},
                {"name": "esrv_svc.exe", "pid": 22804, "cpu": 0.4, "mem_mb": 88},
                {"name": "dwm.exe", "pid": 1520, "cpu": 0.2, "mem_mb": 552}],
    "top_mem": [{"name": "MemCompression", "pid": 3884, "cpu": 0.0, "mem_mb": 924},
                {"name": "OneDrive.Sync.Service.exe", "pid": 4284, "cpu": 3.4, "mem_mb": 850},
                {"name": "vmmem", "pid": 8136, "cpu": 0.0, "mem_mb": 772},
                {"name": "OneDrive.exe", "pid": 16592, "cpu": 5.6, "mem_mb": 771},
                {"name": "msedge.exe", "pid": 27824, "cpu": 0.0, "mem_mb": 765},
                {"name": "Discord.exe", "pid": 10896, "cpu": 0.0, "mem_mb": 737},
                {"name": "explorer.exe", "pid": 29440, "cpu": 0.0, "mem_mb": 704},
                {"name": "dwm.exe", "pid": 1520, "cpu": 0.2, "mem_mb": 552}]}

_PB_DEMO_HIBERNATE = {"enabled": True, "type": "full", "type_source": "registry", "size": 17051308032,
                      "size_pct_of_ram": 40.0, "fast_startup": True, "ram_bytes": 42628270080}

_PB_DEMO_VBS = {"vbs_running": True, "vbs_status": 2, "hvci": True, "hvci_configured": True, "cred_guard": False,
                "dma_protection": True, "hypervisor": True, "secure_boot": True, "uefi": True, "tpm": True,
                "tpm_present": True, "tpm_ready": True, "tpm_spec": "2.0, 0, 1.59", "uefica2023_status": "NotStarted",
                "db2023": None, "kek2023": None, "error": None}

_PB_U = r"C:\Users\andre"
_PB_DEMO_STARTUP_RUN = [
    # hive, bits, name, command, enabled
    ("HKCU", "64", "HPSEU_Host_Launcher", r"C:\Program Files\HP\HP System Event Utility\Host Launcher\HpseuHostLauncher.exe", True),
    ("HKCU", "64", "OneDrive", r'"C:\Program Files\Microsoft OneDrive\OneDrive.exe" /background', True),
    ("HKCU", "64", "Discord", r'"%s\AppData\Local\Discord\Update.exe" --processStart Discord.exe' % _PB_U, False),
    ("HKCU", "64", "LGHUB", r'"C:\Program Files\LGHUB\system_tray\lghub_system_tray.exe" --minimized', True),
    ("HKCU", "64", "Steam", r'"C:\Program Files (x86)\Steam\steam.exe" -silent', False),
    ("HKCU", "64", "EpicGamesLauncher", r'"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe" -silent -launchcontext=boot', False),
    ("HKCU", "64", "Microsoft.Lists", r"C:\Program Files\Microsoft OneDrive\26.168.0830.0006\OneDrive.Sync.Service.exe", True),
    ("HKCU", "64", "Sophos Connect", r"C:\Program Files (x86)\Sophos\Connect\GUI\scgui.exe", True),
    ("HKCU", "64", "org.openvpn.client", r"C:\Program Files (x86)\OpenVPN Connect\OpenVPNConnect.exe --opened-at-login --minimize", True),
    ("HKCU", "64", "electron.app.CurseForge", r"%s\AppData\Local\Programs\CurseForge Windows\CurseForge.exe --minimized" % _PB_U, False),
    ("HKCU", "64", "Windscribe", r'"C:\Program Files\Windscribe\Windscribe.exe" --autostart', True),
    ("HKCU", "64", "MicrosoftEdgeAutoLaunch_19A0A5D68E648AB4E819CDBCFEA90B00", r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --no-startup-window --win-session-start', False),
    ("HKLM", "64", "SecurityHealth", r"%windir%\system32\SecurityHealthSystray.exe", True),
    ("HKLM", "64", "RtkAudUService", r'"C:\WINDOWS\System32\DriverStore\FileRepository\realtekservice.inf_amd64_f4c5e5443290b318\RtkAudUService64.exe" -background', True),
    ("HKLM", "32", "openvpn-gui", r"C:\Program Files (x86)\Sophos\Sophos SSL VPN Client\bin\openvpn-gui.exe", True),
    ("HKLM", "32", "Intel\u00ae Graphics Software", r'"C:\Program Files\Intel\Intel Graphics Software\IntelGraphicsSoftware.exe" -s', True),
    ("HKLM", "32", "X-VPN", r'"C:\Program Files\X-VPN\X-VPN.exe"', False),
]
_PB_DEMO_STARTUP_UWP = [
    ("33C30B79.HyperXNGenuity_0a78dr3hq0pvt", "hyperx.ngenuity2.startup", 0),
    ("AD2F1837.HPPCHardwareDiagnosticsWindows_v10z8vjag6ke6", "HPCDXSupportWnsRegistration", 2),
    ("AD2F1837.myHP_v10z8vjag6ke6", "HPAudioSwitch", 2),
    ("Claude_pzs8sxrjxfjjc", "ClaudeStartup", 0),
    ("Microsoft.GamingApp_8wekyb3d8bbwe", "Xbox.App.Tasks.FullTrustComponent", 0),
    ("Microsoft.M365Companions_8wekyb3d8bbwe", "CalendarStartupId", 0),
    ("Microsoft.M365Companions_8wekyb3d8bbwe", "FilesStartupId", 0),
    ("Microsoft.M365Companions_8wekyb3d8bbwe", "PeopleStartupId", 0),
    ("Microsoft.WindowsTerminal_8wekyb3d8bbwe", "StartTerminalOnLoginTask", 0),
    ("Microsoft.YourPhone_8wekyb3d8bbwe", "YourPhone.Start", 2),
    ("MicrosoftWindows.CrossDevice_cw5n1h2txyewy", "CrossDevice.Start", 2),
    ("MSTeams_8wekyb3d8bbwe", "TeamsTfwStartupTask", 1),
    ("SpotifyAB.SpotifyMusic_zpdnekdrzrea0", "Spotify", 1),
    ("SpotifyAB.SpotifyMusic_zpdnekdrzrea0", "SpotifyLauncher", 2),
]


def _pb_demo_startup():
    out = []
    keys = dict(((h, b), (k, ah, ap)) for h, k, b, ah, ap in STARTUP_RUN)
    off_raw = [3, 0, 0, 0, 0x80, 0x5C, 0x2B, 0x67, 0x2E, 0x31, 0xDC, 0x01]
    for hive, bits, name, cmd, enabled in _PB_DEMO_STARTUP_RUN:
        key, ah, ap = keys[(hive, bits)]
        out.append(_pb_mk_run(hive, key, bits, ah, ap, name, cmd, None if enabled else list(off_raw)))
    counts = collections.Counter(p for p, _t, _s in _PB_DEMO_STARTUP_UWP)
    for pkg, task, st in _PB_DEMO_STARTUP_UWP:
        out.append(_pb_mk_uwp(pkg, task, st, counts[pkg] > 1))
    out.append(_pb_mk_task("\\", "MicrosoftEdgeUpdateTaskMachineCore{6C3B1A0E-5D6F-4C3B-9F71-2B1F0C6E7A11}", "Ready",
                           r"C:\Program Files (x86)\Microsoft\EdgeUpdate\MicrosoftEdgeUpdate.exe", "/c"))
    return out


_PB_DEMO_PROGRAMS = [
    # hive, bits, subkey, name, publisher, version, size_kb, install date, uninstall string, location
    ("HKLM", "32", "{6468C4A5-E47E-405F-B675-A70A70983EA6}", "HP Connection Optimizer", "HP Inc", "2.0.20.0", 0, "20240104",
     r'"C:\Program Files (x86)\InstallShield Installation Information\{6468C4A5-E47E-405F-B675-A70A70983EA6}\setup.exe" -runfromtemp -l0x0409  -removeonly',
     r"C:\Program Files (x86)\HP Inc\HP Connection Optimizer"),
    ("HKLM", "64", "HP_Documentation", "HP Documentation", "HP Inc.", "1.0.0.1", 0, "",
     r'CMD /C "C:\Program Files\HP\Documentation\Doc_Uninstall.cmd"', ""),
    ("HKLM", "64", "OneDriveSetup.exe", "Microsoft OneDrive", "Microsoft Corporation", "26.168.0830.0006", 570368, "",
     r'"C:\Program Files\Microsoft OneDrive\26.168.0830.0006\OneDriveSetup.exe"  /uninstall  /allusers ', ""),
    ("HKLM", "64", "{90C65A6A-1CC0-4C5C-A589-764FE3953B4B}", "Sophos Connect", "Sophos Ltd", "2.5.0146.0918", 32051, "20251015",
     "MsiExec.exe /X{90C65A6A-1CC0-4C5C-A589-764FE3953B4B}", ""),
    ("HKLM", "32", "Sophos SSL VPN Client", "Sophos SSL VPN Client 2.1", "", "2.1", 0, "",
     r"C:\Program Files (x86)\Sophos\Sophos SSL VPN Client\Uninstall.exe", ""),
    ("HKLM", "32", "{35ED3F83-4BDC-4c44-8EC6-6A8301C7413A}", "WebAdvisor by McAfee", "McAfee, LLC", "4.1.2.122", 106906, "",
     r"C:\Program Files\McAfee\WebAdvisor\Uninstaller.exe", r"C:\Program Files\McAfee\WebAdvisor"),
    ("HKLM", "32", "Steam", "Steam", "Valve Corporation", "2.10.91.91", 0, "20250105",
     r"C:\Program Files (x86)\Steam\uninstall.exe", r"C:\Program Files (x86)\Steam"),
    ("HKCU", "64", "Discord", "Discord", "Discord Inc.", "1.0.9171", 411750, "20260830",
     r'"%s\AppData\Local\Discord\Update.exe" --uninstall' % _PB_U, r"%s\AppData\Local\Discord" % _PB_U),
    ("HKCU", "64", "f1e5a9c4-curseforge", "CurseForge Windows 1.281.1", "Overwolf", "1.281.1", 312000, "20260712",
     r'"%s\AppData\Local\Programs\CurseForge Windows\Uninstall CurseForge Windows.exe" /currentuser' % _PB_U, ""),
    ("HKCU", "64", "Anaconda3 2024.06-1 (Python 3.12.4 64-bit)", "Anaconda3 2024.06-1 (Python 3.12.4 64-bit)",
     "Anaconda, Inc.", "2024.06-1", 7999488, "20250614", r'"%s\anaconda3\Uninstall-Anaconda3.exe"' % _PB_U,
     r"%s\anaconda3" % _PB_U),
    ("HKCU", "64", "{3F1F1B3C-PY312}", "Python 3.12.10 (64-bit)", "Python Software Foundation", "3.12.10150.0", 104448,
     "20260930", r'"%s\AppData\Local\Package Cache\{3F1F1B3C}\python-3.12.10-amd64.exe"  /uninstall' % _PB_U, ""),
    ("HKLM", "64", "{B2FE1952-0186-46C3-BAEC-A80AA35AC5B8}_Display.Driver", "NVIDIA Graphics Driver 592.82",
     "NVIDIA Corporation", "592.82", 0, "20260602",
     r'"C:\WINDOWS\SysWOW64\RunDll32.EXE" "C:\Program Files\NVIDIA Corporation\Installer2\InstallerCore\NVI2.DLL",UninstallPackage Display.Driver',
     ""),
    ("HKLM", "64", "{B2FE1952-0186-46C3-BAEC-A80AA35AC5B8}_NvApp", "NVIDIA App 11.0.5.420", "NVIDIA Corporation",
     "11.0.5.420", 0, "20260602",
     r'"C:\WINDOWS\SysWOW64\RunDll32.EXE" "C:\Program Files\NVIDIA Corporation\Installer2\InstallerCore\NVI2.DLL",UninstallPackage NvApp',
     ""),
    ("HKLM", "64", "{771FD6B0-FA20-440A-A002-3B3BAC16DC50}_is1", "Microsoft Visual Studio Code", "Microsoft Corporation",
     "1.105.1", 411000, "20261010", r'"C:\Program Files\Microsoft VS Code\unins000.exe"', ""),
    ("HKLM", "64", "{8D5A6F0B-OPENVPN}", "OpenVPN Connect", "OpenVPN Inc.", "3.7.1", 98000, "20250901",
     "MsiExec.exe /I{8D5A6F0B-1A2B-4C3D-9E8F-0A1B2C3D4E5F}", ""),
    ("HKLM", "64", "Windscribe", "Windscribe", "Windscribe Limited", "2.16.8", 145000, "20260301",
     r'"C:\Program Files\Windscribe\uninstall.exe"', ""),
    ("HKLM", "64", "X-VPN", "X-VPN", "Free Connected Limited", "77.4", 120000, "20250410",
     r"C:\Program Files\X-VPN\uninst.exe", ""),
    ("HKLM", "64", "LGHUB", "LGHUB", "Logitech", "2026.6.794.1", 520000, "20240302",
     r'"C:\Program Files\LGHUB\lghub_updater.exe" --uninstall', ""),
    ("HKLM", "64", "O365HomePremRetail - pt-br", "Microsoft 365 - pt-br", "Microsoft Corporation", "16.0.19328.20190",
     0, "", r'"C:\Program Files\Common Files\Microsoft Shared\ClickToRun\OfficeClickToRun.exe" scenario=install', ""),
]

_PB_DEMO_APPX = [
    ("Clipchamp.Clipchamp", "4.6.10420.0", "yxz26nhyzhsrt"), ("AD2F1837.HPPrivacySettings", "1.6.4.0", "v10z8vjag6ke6"),
    ("Microsoft.WindowsMaps", "1.0.65.0", "8wekyb3d8bbwe"), ("Microsoft.BingNews", "1.0.2.0", "8wekyb3d8bbwe"),
    ("Microsoft.MixedReality.Portal", "2000.22041.1123.0", "8wekyb3d8bbwe"),
    ("Microsoft.People", "10.2202.100.0", "8wekyb3d8bbwe"),
    ("Microsoft.MicrosoftSolitaireCollection", "4.27.9181.0", "8wekyb3d8bbwe"),
    ("33C30B79.HyperXNGenuity", "2.1.4.0", "0a78dr3hq0pvt"), ("AD2F1837.myHP", "27.52.84.0", "v10z8vjag6ke6"),
    ("AD2F1837.HPPCHardwareDiagnosticsWindows", "2.9.3.0", "v10z8vjag6ke6"),
    ("Microsoft.YourPhone", "1.26092.84.0", "8wekyb3d8bbwe"), ("MSTeams", "26261.1203.4074.4513", "8wekyb3d8bbwe"),
    ("Microsoft.M365Companions", "1.2609.2.0", "8wekyb3d8bbwe"),
    ("MicrosoftWindows.CrossDevice", "1.26091.31.0", "cw5n1h2txyewy"),
    ("SpotifyAB.SpotifyMusic", "1.270.535.0", "zpdnekdrzrea0"), ("Microsoft.GamingApp", "2609.1001.32.0", "8wekyb3d8bbwe"),
    ("Microsoft.XboxGamingOverlay", "7.326.9122.0", "8wekyb3d8bbwe"),
    ("Microsoft.WindowsCalculator", "11.2508.4.0", "8wekyb3d8bbwe"),
    ("Microsoft.WindowsTerminal", "1.23.12681.0", "8wekyb3d8bbwe"),
]

_PB_DEMO_GAMES = [
    ("244210", "Assetto Corsa", "assettocorsa", ["acs.exe"]),
    ("4747510", "BOMBANANA! Demo", "BOMBANANA! Demo", ["BOMBANANA.exe"]),
    ("202970", "Call of Duty: Black Ops II", "Call of Duty Black Ops II", ["t6mp.exe", "t6sp.exe", "t6zm.exe"]),
    ("2567870", "Chained Together", "ChainedTogether",
     [r"ChainedTogether\Binaries\Win64\ChainedTogether-Win64-Shipping.exe"]),
    ("330020", "Children of Morta", "ChildrenOfMorta", ["ChildrenOfMorta.exe"]),
    ("730", "Counter-Strike 2", "Counter-Strike Global Offensive", [r"game\bin\win64\cs2.exe"]),
    ("2920570", "Dale & Dawson Stationery Supplies", "Dale&Dawson", ["DDSS.exe"]),
    ("1422450", "Deadlock", "Deadlock", [r"game\bin\win64\deadlock.exe"]),
    ("1222140", "Detroit: Become Human", "Detroit Become Human", ["DetroitBecomeHuman.exe"]),
    ("1966720", "Lethal Company", "Lethal Company", ["Lethal Company.exe"]),
    ("3097560", "Liar's Bar", "Liar's Bar", ["Liar's Bar.exe"]),
    ("2827200", "MIMESIS", "MIMESIS", ["MIMESIS.exe"]),
    ("1509960", "PICO PARK", "PICO_PARK_ONLINE", ["pico_park.exe"]),
    ("880940", "Pummel Party", "Pummel Party", ["PummelParty.exe"]),
    ("252950", "Rocket League", "rocketleague", [r"Binaries\Win64\RocketLeague.exe"]),
    ("289070", "Sid Meier's Civilization VI", "Sid Meier's Civilization VI",
     [r"Base\Binaries\Win64Steam\CivilizationVI_DX12.exe", r"Base\Binaries\Win64Steam\CivilizationVI.exe"]),
    ("2001120", "Split Fiction", "Split Fiction", [r"Split\Binaries\Win64\SplitFiction.exe"]),
]
# v2 pinned these 17 main exes to the RTX (his backup.json): demo state mirrors that
_PB_DEMO_GPU_PREF = dict(
    ((r"c:\program files (x86)\steam\steamapps\common\%s\%s" % (inst, rels[0])).lower(), "GpuPreference=2;")
    for _a, _n, inst, rels in _PB_DEMO_GAMES)

_PB_DEMO_ADAPTERS = [{"name": "Ethernet", "desc": "Realtek Gaming GbE Family Controller", "if_index": 12,
                      "speed": "1 Gbps", "bps": 1000000000, "medium": "802.3", "virtual": False,
                      "driver": "10.71.1015.2025", "kind": "ethernet", "is_default": True,
                      "adv": {"*EEE": "1", "EnableGreenEthernet": "1", "AdvancedEEE": "0", "PowerSavingMode": "1",
                              "*FlowControl": "3", "*InterruptModeration": "1", "*SpeedDuplex": "0",
                              "*JumboPacket": "1514", "*WakeOnMagicPacket": "1"}}]

_PB_DEMO_DRIVES = [{"letter": "C", "mount": "C:\\", "label": "Windows", "fstype": "NTFS", "drive_type": "fixed",
                    "total": 1022779977728, "used": 895263797248, "free": 127516180480, "pct": 87.5, "disk": 0,
                    "system": True, "media": "SSD", "bus": "NVMe", "model": "KBG50ZNV1T02 KIOXIA", "health": "Healthy",
                    "temp_c": 39, "temp_max_c": 81, "wear_pct": 2, "read_errors": 0, "write_errors": 0,
                    "power_on_hours": 2910, "smart_source": "storage", "needs_admin": False}]

_PB_DEMO_AV = {"sc": [{"name": "Windows Defender", "state": 397568, "exe": "windowsdefender://",
                       "rep": r"%ProgramFiles%\Windows Defender\MsMpeng.exe", "ts": "Fri, 31 Oct 2026 12:00:00 GMT"}],
               "mp": {"mode": "Normal", "av": True, "rtp": True, "tamper": True, "ver": "4.18.25090.3009", "sig_age": 0}}

_PB_DEMO_EVENTS = {"ok": True, "n": 1,
                   "groups": [{"p": "Microsoft-Windows-Kernel-Power", "id": 41, "lv": 1, "n": 1,
                               "last": "2026-10-12T23:41:07.000Z"}],
                   "kp41": [{"t": "2026-10-12T23:41:07.000Z", "code": "0", "btn": "133420212671234567", "sleep": "0"}],
                   "crashes": []}

_PB_DEMO_LEFTOVERS = {"bcd": {}, "reg": {"Win32PrioritySeparation": 2, "SystemResponsiveness": 20,
                                         "NetworkThrottlingIndex": 10}, "sysmain_start": "automatic"}


