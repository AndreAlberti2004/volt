# ===========================================================================
# MODULE 83_oc.py
# ===========================================================================
# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# 83_oc.py  [E2]  GPU clock offsets (NVIDIA, through nvml.dll with ctypes): status, apply, reset, stepwise stability
# scan, profile. No voltage, no power limit, no CPU, no driver, no injection.
#
# Method (probed per axis, best first; probing only reads):
#   1. nvmlDeviceGetClockOffsets / nvmlDeviceSetClockOffsets  (nvmlClockOffset_t v1, 24 bytes, version 0x1000018,
#      pstate P0, type NVML_CLOCK_GRAPHICS=0 / NVML_CLOCK_MEM=2; min/max come back in the same struct)
#   2. nvmlDeviceGet/SetGpcClkVfOffset + nvmlDeviceGet/SetMemClkVfOffset (+ Get*MinMaxVfOffset for the driver range)
#   Layouts and names taken from nvidia-ml-py 13.620.70 (pynvml.py), not from memory.
#
# Units. Everything outside the device class (API, journal, limits, profile, UI) is "displayed MHz": the change of the
#   clock as NVML / nvidia-smi / MSI Afterburner REPORT it (RTX 4060 Laptop memory: ~8001 MHz under load). The
#   driver's memory offset is in data-rate units, twice that (nvidia-settings / LACT show the doubled figure:
#   Afterburner +500 = NVML +1000). The device class writes mem * OC_MEM_NVML_FACTOR and divides on read. A memory
#   scan records the measured clock change per step (scan.mem_unit_check) so the factor can be confirmed on the card.
#
# Safety. Hard limits below are enforced here (and never past the driver-reported range); apply / scan need
#   confirm == "APLICAR"; temperature guard 87 C (+ NVML margin-to-slowdown; NVML has no public hotspot reading);
#   every write goes through the central journal (dedicated kind "gpu_oc": write-ahead, read back, 3-way revert);
#   offsets are reverted when VOLT closes (unless setting oc_keep_until_reboot), after a crash at the next start, and
#   a reboot clears them in the driver. Any scan failure puts stock (0/0) back at once; cancel puts back the values
#   that were there before the scan.
#
# DEMO / Linux: OcSimDevice simulates an RTX 4060 Laptop (driver range, live telemetry, a core that resets the driver
#   above +135 MHz and a memory that shows artifacts above +400 MHz), so the whole flow can be run and screenshotted.
# ---------------------------------------------------------------------------

OC_KIND = "gpu_oc"
OC_CONFIRM = "APLICAR"
OC_LIMITS = {"core_min": -200, "core_max": 150, "mem_min": -500, "mem_max": 500, "step_core": 15, "step_mem": 50}
OC_TEMP_ABORT_C = 87                # scan abort / apply refusal above this GPU temperature
OC_MARGIN_MIN_C = 2                 # NVML margin to the slowdown threshold at or below this = "hot spot at its limit"
OC_MARGIN_STEPS = 2                 # scan result = last stable minus this many steps
OC_MEM_NVML_FACTOR = 2              # driver memory offset units per displayed MHz (see header)
OC_SCAN_SECONDS = (10, 300, 45)     # min, max, default seconds per step
OC_BASELINE_MAX_S = 20              # the stock baseline step is shorter
OC_RESET_CHECK_EVERY = 5            # ticks between offset read-backs / event-log checks for driver resets
OC_NO_TEMP_TICKS = 3                # consecutive ticks without a temperature reading = the guard is blind: fail
OC_MEM_UNIT_RANGE = (0.7, 1.3)      # measured / written memory change must land here (confirms OC_MEM_NVML_FACTOR)
OC_STOP_WAIT_S = 20.0               # reset / shutdown wait this long for a scan to put the card back itself
OC_DEMO_TICK_S = 0.12               # demo: one simulated second per 0.12 s, so a 10-step scan takes about a minute
OC_LIVE_IDLE_S = 30.0               # live SSE ticker runs this long after the last status/live call
OC_BOOT_TOLERANCE_S = 180.0
OC_PROFILE_FILE = os.path.join(DATA_DIR, "oc_profile.json")
OC_SCAN_FILE = os.path.join(DATA_DIR, "oc_scan.json")
OC_UNIT_FILE = os.path.join(DATA_DIR, "oc_mem_unit.json")
OC_STATE_FILE = os.path.join(DATA_DIR, "oc_state.json")   # last offsets VOLT wrote or read; read by the overlay runtime
OC_SRC_APPLY = "oc:apply"
OC_SRC_SCAN = "oc:scan"

NVML_SUCCESS = 0
NVML_ERR_NOT_SUPPORTED = 3
NVML_ERR_NO_PERMISSION = 4
NVML_ERR_NOT_FOUND = 6
NVML_ERR_LIB_NOT_FOUND = 12
NVML_ERR_FN_NOT_FOUND = 13
NVML_ERR_GPU_LOST = 15
NVML_ERR_FATAL = (1, 9, 10, 15, 16, 18, 999)  # uninit, driver not loaded, timeout, lost, reset required, mismatch, unknown
NVML_CLOCK_GRAPHICS = 0
NVML_CLOCK_MEM = 2
NVML_PSTATE_0 = 0
OC_THROTTLE_BITS = ((0x1, "idle"), (0x2, "app_clocks"), (0x4, "sw_power_cap"), (0x8, "hw_slowdown"),
                    (0x10, "sync_boost"), (0x20, "sw_thermal"), (0x40, "hw_thermal"), (0x80, "hw_power_brake"),
                    (0x100, "display_clock"))
OC_NVML_ERRORS = {1: "uninitialized", 2: "invalid argument", 3: "not supported", 4: "no permission",
                  6: "not found", 9: "driver not loaded", 10: "timeout", 12: "nvml.dll not found",
                  13: "function not found", 15: "GPU is lost", 16: "reset required",
                  18: "driver/library version mismatch", 25: "argument version mismatch", 999: "unknown error"}


class OcNvmlClockOffset(ctypes.Structure):
    """nvmlClockOffset_t (v1): version, type (nvmlClockType_t), pstate (nvmlPstates_t), offset, min, max."""
    _fields_ = [("version", ctypes.c_uint), ("type", ctypes.c_uint), ("pstate", ctypes.c_uint),
                ("clockOffsetMHz", ctypes.c_int), ("minClockOffsetMHz", ctypes.c_int),
                ("maxClockOffsetMHz", ctypes.c_int)]


class OcNvmlUtilization(ctypes.Structure):
    """nvmlUtilization_t"""
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class OcNvmlMarginTemperature(ctypes.Structure):
    """nvmlMarginTemperature_v1_t"""
    _fields_ = [("version", ctypes.c_uint), ("marginTemperature", ctypes.c_int)]


def oc_nvml_struct_version(struct_cls, ver=1):
    """NVML_STRUCT_VERSION(name, ver) = sizeof(struct) | (ver << 24)."""
    return ctypes.sizeof(struct_cls) | (ver << 24)


OC_NVML_CLOCK_OFFSET_V1 = oc_nvml_struct_version(OcNvmlClockOffset)         # 0x1000018
OC_NVML_MARGIN_TEMP_V1 = oc_nvml_struct_version(OcNvmlMarginTemperature)    # 0x1000008

OC_REASONS = {
    "driver_reset": L("The display driver reset (Windows event nvlddmkm 153/13/14 or Display 4101).",
                      "O driver de vídeo reiniciou (evento do Windows nvlddmkm 153/13/14 ou Display 4101)."),
    "nvml": L("The GPU stopped answering NVML (driver error).", "A GPU parou de responder ao NVML (erro do driver)."),
    "artifacts": L("The GPU test found calculation errors (artifacts).",
                   "O teste de GPU encontrou erros de cálculo (artefatos)."),
    "load_lost": L("The GPU test lost its graphics context (driver reset).",
                   "O teste de GPU perdeu o contexto gráfico (driver reiniciou)."),
    "load_died": L("The GPU test window stopped reporting.", "A janela do teste de GPU parou de responder."),
    "no_load": L("The GPU was not under load (test window hidden or closed), so stability could not be checked.",
                 "A GPU não estava sob carga (janela do teste oculta ou fechada), então não deu para checar."),
    "clock_collapse": L("The GPU clock collapsed under load.", "O clock da GPU despencou sob carga."),
    "temp": L("GPU above %d C: stopped for safety." % OC_TEMP_ABORT_C,
              "GPU acima de %d C: parei por segurança." % OC_TEMP_ABORT_C),
    "hotspot": L("The GPU reached its thermal slowdown limit (driver margin): stopped for safety.",
                 "A GPU chegou ao limite térmico do driver (margem): parei por segurança."),
    "readback": L("The driver did not keep the offset VOLT wrote.", "O driver não manteve o offset que o VOLT gravou."),
    "write": L("The driver refused the offset.", "O driver recusou o offset."),
    "load_failed": L("The GPU test could not start.", "O teste de GPU não conseguiu iniciar."),
    "cancelled": L("Cancelled.", "Cancelado."),
    "unit": L("The memory clock did not move as much as the offset VOLT wrote (unit check failed), so memory tuning "
              "stays off on this driver.",
              "O clock da memória não mudou o quanto o VOLT gravou (checagem de unidade falhou), então o ajuste de "
              "memória fica desligado neste driver."),
    "error": L("Unexpected error during the scan.", "Erro inesperado durante a varredura."),
}
# reasons that blame the offset (outcome "failed"); the rest stop the scan without a verdict (outcome "aborted")
OC_FAIL_REASONS = ("driver_reset", "nvml", "artifacts", "load_lost", "clock_collapse", "readback", "write")

_OC_LOCK = threading.RLock()
_OC = {"dev": None, "scan": None, "interest": 0.0, "ticker": None, "shutdown": False}


class OcDevError(Exception):
    def __init__(self, fn, code, text=None):
        self.fn = fn
        self.code = code
        Exception.__init__(self, "%s: %s (%s)" % (fn, text or OC_NVML_ERRORS.get(code, "error"), code))


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def oc_boot_epoch():
    """Wall-clock time of the last boot (seconds since epoch), stdlib only. None when unknown."""
    try:
        if IS_WIN:
            k32 = ctypes.windll.kernel32
            k32.GetTickCount64.restype = ctypes.c_ulonglong
            return time.time() - k32.GetTickCount64() / 1000.0
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            return time.time() - float(f.read().split()[0])
    except Exception:
        return None


def oc_throttle_names(bits):
    if bits is None:
        return []
    return [name for bit, name in OC_THROTTLE_BITS if int(bits) & bit]


def oc_effective_limits(driver_range=None):
    """Contract limits intersected with the driver-reported range (displayed MHz). Never wider than either."""
    lim = dict(OC_LIMITS)
    dr = driver_range or {}
    for k, pick in (("core_min", max), ("core_max", min), ("mem_min", max), ("mem_max", min)):
        v = dr.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            lim[k] = int(pick(lim[k], int(v)))
    for a in ("core", "mem"):
        lim[a + "_max"] = max(lim[a + "_max"], 0)
        lim[a + "_min"] = min(lim[a + "_min"], 0)
    return lim


_OC_INT_RX = re.compile(r"^\s*[-+]?\d{1,6}\s*$")


def oc_parse_offset(v, name):
    """Integer MHz from a JSON value (int, integral float, plain integer string). ApiError otherwise."""
    if isinstance(v, bool) or v is None:
        f = None
    elif isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str) and _OC_INT_RX.match(v):
        f = float(int(v))
    else:
        f = None
    if f is None or f != f or abs(f) > 100000 or abs(f - round(f)) > 1e-9:
        raise ApiError(400, L("%s must be a whole number of MHz." % name,
                              "%s precisa ser um número inteiro de MHz." % name))
    return int(round(f))


def oc_check_limits(core, mem, lim):
    """Refuse (ApiError 400) any value outside the hard limits. Returns (core, mem)."""
    bad = []
    if not lim["core_min"] <= core <= lim["core_max"]:
        bad.append("core %+d (%+d..%+d)" % (core, lim["core_min"], lim["core_max"]))
    if not lim["mem_min"] <= mem <= lim["mem_max"]:
        bad.append("mem %+d (%+d..%+d)" % (mem, lim["mem_min"], lim["mem_max"]))
    if bad:
        txt = ", ".join(bad)
        raise ApiError(400, L("Outside VOLT's safe limits: %s MHz. Nothing was changed." % txt,
                              "Fora dos limites seguros do VOLT: %s MHz. Nada foi alterado." % txt), txt)
    return core, mem


def oc_clamp_offsets(core, mem, lim):
    """Internal clamp (scan points): always inside the hard limits."""
    return (int(clamp(int(core), lim["core_min"], lim["core_max"])),
            int(clamp(int(mem), lim["mem_min"], lim["mem_max"])))


def oc_require_confirm(body):
    if not isinstance(body, dict) or body.get("confirm") != OC_CONFIRM:
        raise ApiError(400, L('Hardware change refused: the request must carry confirm "%s".' % OC_CONFIRM,
                              'Mudança de hardware recusada: o pedido precisa do campo confirm "%s".' % OC_CONFIRM),
                       "confirm_required")


# ---------------------------------------------------------------------------
# Windows event log: driver resets since a moment (System log)
# ---------------------------------------------------------------------------

def oc_driver_resets_since(since_epoch):
    """nvlddmkm 153/13/14 + Display 4101 in the System log since since_epoch. None = could not tell."""
    if not IS_WIN or DEMO:
        return None
    try:
        ms = int(max(1.0, time.time() - since_epoch + 2.0) * 1000)
        xq = ("*[System[(Provider[@Name='nvlddmkm'] and (EventID=153 or EventID=13 or EventID=14)) or "
              "(Provider[@Name='Display'] and EventID=4101)] and System[TimeCreated[timediff(@SystemTime) <= %d]]]" % ms)
        rc, out, _err = run([sys_exe("wevtutil.exe"), "qe", "System", "/q:" + xq, "/c:20", "/rd:true", "/f:xml"],
                            timeout=15, quiet=True)
        if rc != 0:
            return None
        return (out or "").count("<Event ")
    except Exception:
        log_exc("oc: reset event query")
        return None


# ---------------------------------------------------------------------------
# Real device: nvml.dll through ctypes
# ---------------------------------------------------------------------------

class OcNvmlDevice(object):
    sim = False

    def __init__(self, index=0):
        self.index = index
        self.lib = None
        self.h = None
        self.axis = {"core": None, "mem": None}      # per-axis method: "co" (ClockOffsets) | "vf" | None
        self._probe = None
        self._lock = threading.RLock()

    # -- library -----------------------------------------------------------
    def _load(self):
        paths = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "nvml.dll"),
                 os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "NVIDIA Corporation", "NVSMI",
                              "nvml.dll")]
        for p in paths:
            if os.path.isfile(p):
                try:
                    return ctypes.CDLL(p)
                except OSError as e:
                    log("oc: could not load %s: %s" % (p, e), level="warn")
        raise OcDevError("load", NVML_ERR_LIB_NOT_FOUND)

    def _fn(self, names):
        for n in ((names,) if isinstance(names, str) else names):
            try:
                f = getattr(self.lib, n)
            except AttributeError:
                continue
            f.restype = ctypes.c_int
            return f
        return None

    def has(self, names):
        return self.lib is not None and self._fn(names) is not None

    def call(self, names, *args):
        name = names if isinstance(names, str) else names[0]
        f = self._fn(names) if self.lib is not None else None
        if f is None:
            raise OcDevError(name, NVML_ERR_FN_NOT_FOUND)
        ret = f(*args)
        if ret != NVML_SUCCESS:
            raise OcDevError(name, ret, self._errstr(ret))
        return ret

    def _errstr(self, code):
        try:
            f = self.lib.nvmlErrorString
            f.restype = ctypes.c_char_p
            s = f(ctypes.c_int(code))
            return s.decode("utf-8", "replace") if s else None
        except Exception:
            return None

    def open(self):
        with self._lock:
            if self.h is not None:
                return self
            if self.lib is None:
                self.lib = self._load()
            self.call(("nvmlInit_v2", "nvmlInit"))
            n = ctypes.c_uint(0)
            self.call(("nvmlDeviceGetCount_v2", "nvmlDeviceGetCount"), ctypes.byref(n))
            if n.value <= self.index:
                raise OcDevError("nvmlDeviceGetCount", NVML_ERR_NOT_FOUND, "no NVIDIA GPU")
            h = ctypes.c_void_p()
            self.call(("nvmlDeviceGetHandleByIndex_v2", "nvmlDeviceGetHandleByIndex"), ctypes.c_uint(self.index),
                      ctypes.byref(h))
            self.h = h
            return self

    def reopen(self):
        """After a driver reset the device handle can be stale: shut NVML down and open it again."""
        with self._lock:
            self.h = None
            try:
                self.call("nvmlShutdown")
            except Exception:
                pass
            return self.open()

    def close(self):
        with self._lock:
            if self.h is not None:
                self.h = None
                try:
                    self.call("nvmlShutdown")
                except Exception:
                    pass

    # -- offsets -----------------------------------------------------------
    def _co_get(self, ctype):
        s = OcNvmlClockOffset(version=OC_NVML_CLOCK_OFFSET_V1, type=ctype, pstate=NVML_PSTATE_0)
        self.call("nvmlDeviceGetClockOffsets", self.h, ctypes.byref(s))
        return s

    def probe(self, force=False):
        """{core, mem, method, reason, range (displayed MHz) | None, codes}. Cached; only reads, never writes."""
        with self._lock:
            if self._probe is not None and not force:
                return copy.deepcopy(self._probe)
            out = {"core": False, "mem": False, "method": None, "reason": None, "range": None, "codes": {}}
            try:
                self.open()
            except OcDevError as e:
                out["reason"] = oc_reason_unsupported(e.code)
                out["codes"]["open"] = e.code
                self._probe = out
                return copy.deepcopy(out)
            rng = {}
            self.axis = {"core": None, "mem": None}
            for axis, ctype, fac in (("core", NVML_CLOCK_GRAPHICS, 1), ("mem", NVML_CLOCK_MEM, OC_MEM_NVML_FACTOR)):
                if self.has("nvmlDeviceGetClockOffsets"):
                    try:
                        s = self._co_get(ctype)
                        if s.minClockOffsetMHz < s.maxClockOffsetMHz:
                            self.axis[axis] = "co"
                            rng[axis + "_min"] = int(s.minClockOffsetMHz / fac)
                            rng[axis + "_max"] = int(s.maxClockOffsetMHz / fac)
                        else:
                            out["codes"][axis] = NVML_ERR_NOT_SUPPORTED
                    except OcDevError as e:
                        out["codes"][axis] = e.code
                if self.axis[axis] is None:
                    getn = "nvmlDeviceGetGpcClkVfOffset" if axis == "core" else "nvmlDeviceGetMemClkVfOffset"
                    mmn = "nvmlDeviceGetGpcClkMinMaxVfOffset" if axis == "core" else "nvmlDeviceGetMemClkMinMaxVfOffset"
                    if self.has(getn):
                        try:
                            v = ctypes.c_int(0)
                            self.call(getn, self.h, ctypes.byref(v))
                            self.axis[axis] = "vf"
                            out["codes"].pop(axis, None)
                            try:
                                lo, hi = ctypes.c_int(0), ctypes.c_int(0)
                                self.call(mmn, self.h, ctypes.byref(lo), ctypes.byref(hi))
                                if lo.value < hi.value:
                                    rng[axis + "_min"] = int(lo.value / fac)
                                    rng[axis + "_max"] = int(hi.value / fac)
                            except OcDevError:
                                pass
                        except OcDevError as e:
                            out["codes"][axis] = e.code
                out[axis] = self.axis[axis] is not None
            m = [self.axis["core"], self.axis["mem"]]
            out["method"] = "nvml_clock_offsets" if "co" in m else ("nvml_vf_offset" if "vf" in m else None)
            out["range"] = rng or None
            if not (out["core"] and out["mem"]):
                code = out["codes"].get("core", out["codes"].get("mem", NVML_ERR_NOT_SUPPORTED))
                out["reason"] = oc_reason_unsupported(code, partial=out["core"] or out["mem"])
            self._probe = out
            return copy.deepcopy(out)

    def mark_unsupported(self, code):
        """A write came back NOT_SUPPORTED / NO_PERMISSION: report it honestly from now on."""
        with self._lock:
            p = self.probe()
            p["core"] = p["mem"] = False
            p["reason"] = oc_reason_unsupported(code)
            p["codes"]["write"] = code
            self._probe = p

    def get_offsets(self):
        with self._lock:
            self.open()
            self.probe()
            out = []
            for axis, ctype, fac in (("core", NVML_CLOCK_GRAPHICS, 1), ("mem", NVML_CLOCK_MEM, OC_MEM_NVML_FACTOR)):
                m = self.axis[axis]
                if m == "co":
                    raw = self._co_get(ctype).clockOffsetMHz
                elif m == "vf":
                    v = ctypes.c_int(0)
                    self.call("nvmlDeviceGetGpcClkVfOffset" if axis == "core" else "nvmlDeviceGetMemClkVfOffset",
                              self.h, ctypes.byref(v))
                    raw = v.value
                else:
                    raw = 0
                out.append(int(round(raw / float(fac))))
            return out[0], out[1]

    def set_offsets(self, core, mem):
        """Write both axes (displayed MHz). Raises OcDevError. Callers have already checked the hard limits."""
        with self._lock:
            self.open()
            self.probe()
            for axis, ctype, val, fac in (("core", NVML_CLOCK_GRAPHICS, core, 1),
                                          ("mem", NVML_CLOCK_MEM, mem, OC_MEM_NVML_FACTOR)):
                m = self.axis[axis]
                if m is None:
                    if val:
                        raise OcDevError("set_" + axis, NVML_ERR_NOT_SUPPORTED)
                    continue
                raw = int(val) * fac
                if m == "co":
                    s = OcNvmlClockOffset(version=OC_NVML_CLOCK_OFFSET_V1, type=ctype, pstate=NVML_PSTATE_0,
                                          clockOffsetMHz=raw)
                    self.call("nvmlDeviceSetClockOffsets", self.h, ctypes.byref(s))
                else:
                    self.call("nvmlDeviceSetGpcClkVfOffset" if axis == "core" else "nvmlDeviceSetMemClkVfOffset",
                              self.h, ctypes.c_int(raw))

    # -- readings ----------------------------------------------------------
    def _u(self, name, *pre):
        v = ctypes.c_uint(0)
        try:
            self.call(name, self.h, *(pre + (ctypes.byref(v),)))
            return v.value
        except OcDevError as e:
            if e.code in NVML_ERR_FATAL:
                raise
            return None

    def telemetry(self):
        with self._lock:
            self.open()
            out = {"core_clock_mhz": self._u("nvmlDeviceGetClockInfo", ctypes.c_uint(NVML_CLOCK_GRAPHICS)),
                   "mem_clock_mhz": self._u("nvmlDeviceGetClockInfo", ctypes.c_uint(NVML_CLOCK_MEM)),
                   "temp_c": self._u("nvmlDeviceGetTemperature", ctypes.c_uint(0)),
                   "hotspot_c": None, "fan_pct": self._u("nvmlDeviceGetFanSpeed")}
            if out["core_clock_mhz"] is None:
                # the graphics clock is the one reading every NVIDIA GPU has; without it the GPU is not answering
                raise OcDevError("nvmlDeviceGetClockInfo", NVML_ERR_GPU_LOST, "no clock reading")
            p = self._u("nvmlDeviceGetPowerUsage")
            lim = self._u("nvmlDeviceGetEnforcedPowerLimit")
            out["power_w"] = round(p / 1000.0, 1) if p is not None else None
            out["power_limit_w"] = round(lim / 1000.0, 1) if lim is not None else None
            ut = OcNvmlUtilization()
            try:
                self.call("nvmlDeviceGetUtilizationRates", self.h, ctypes.byref(ut))
                out["util_pct"] = int(ut.gpu)
            except OcDevError as e:
                if e.code in NVML_ERR_FATAL:
                    raise
                out["util_pct"] = None
            bits = ctypes.c_ulonglong(0)
            try:
                self.call(("nvmlDeviceGetCurrentClocksEventReasons", "nvmlDeviceGetCurrentClocksThrottleReasons"),
                          self.h, ctypes.byref(bits))
                out["throttle"] = oc_throttle_names(bits.value)
            except OcDevError:
                out["throttle"] = []
            ps = self._u("nvmlDeviceGetPerformanceState")
            out["pstate"] = ("P%d" % ps) if ps is not None and ps < 32 else None
            mt = OcNvmlMarginTemperature(version=OC_NVML_MARGIN_TEMP_V1)
            try:
                self.call("nvmlDeviceGetMarginTemperature", self.h, ctypes.byref(mt))
                out["margin_c"] = int(mt.marginTemperature)
            except OcDevError:
                out["margin_c"] = None
            return out

    def _s(self, name, n, with_handle=True):
        buf = ctypes.create_string_buffer(n)
        try:
            if with_handle:
                self.call(name, self.h, buf, ctypes.c_uint(n))
            else:
                self.call(name, buf, ctypes.c_uint(n))
            return buf.value.decode("utf-8", "replace")
        except OcDevError:
            return None

    def info(self):
        with self._lock:
            try:
                self.open()
            except OcDevError:
                return {"name": None, "driver": None, "vbios": None, "pstate": None}
            try:
                ps = self._u("nvmlDeviceGetPerformanceState")
            except OcDevError:
                ps = None
            return {"name": self._s("nvmlDeviceGetName", 96),
                    "driver": self._s("nvmlSystemGetDriverVersion", 80, False),
                    "vbios": self._s("nvmlDeviceGetVbiosVersion", 32),
                    "pstate": ("P%d" % ps) if ps is not None and ps < 32 else None}

    def driver_resets_since(self, since_epoch):
        return oc_driver_resets_since(since_epoch)


class OcDryDevice(OcNvmlDevice):
    """--dry-run on Windows: real readings, offsets only held in memory."""

    def __init__(self, index=0):
        OcNvmlDevice.__init__(self, index)
        self._dry = None

    def get_offsets(self):
        if self._dry is None:
            try:
                self._dry = tuple(OcNvmlDevice.get_offsets(self))
            except OcDevError:
                self._dry = (0, 0)
        return self._dry

    def set_offsets(self, core, mem):
        self._dry = (int(core), int(mem))


def oc_reason_unsupported(code, partial=False):
    guide = L(" Alternative: NVIDIA App > System > Performance > Automatic tuning (NVIDIA's own scanner; it keeps the "
              "result across reboots).",
              " Alternativa: NVIDIA App > Sistema > Desempenho > Ajuste automático (o scanner da própria NVIDIA; ele "
              "mantém o resultado entre reinícios).")
    if code == NVML_ERR_NO_PERMISSION:
        base = L("The NVIDIA driver refused permission to change clocks. Run VOLT as administrator.",
                 "O driver da NVIDIA negou permissão para mudar clocks. Abra o VOLT como administrador.")
    elif code == NVML_ERR_LIB_NOT_FOUND:
        base = L("nvml.dll was not found (no NVIDIA driver).", "O nvml.dll não foi encontrado (sem driver NVIDIA).")
    elif code == NVML_ERR_FN_NOT_FOUND:
        base = L("This NVIDIA driver has no clock offset functions in NVML.",
                 "Este driver da NVIDIA não tem as funções de offset de clock no NVML.")
    elif code == NVML_ERR_NOT_FOUND:
        base = L("No NVIDIA GPU found.", "Nenhuma GPU NVIDIA encontrada.")
    else:
        what = OC_NVML_ERRORS.get(code, code)
        base = L("The NVIDIA driver does not allow clock offsets on this GPU (NVML: %s)." % what,
                 "O driver da NVIDIA não permite offsets de clock nesta GPU (NVML: %s)." % what)
    if partial:
        base = L("The driver allows only one of the two offsets (core / memory). " + base["en"],
                 "O driver só permite um dos dois offsets (núcleo / memória). " + base["pt"])
    return {"en": base["en"] + guide["en"], "pt": base["pt"] + guide["pt"]}


# ---------------------------------------------------------------------------
# Simulated device (DEMO, Linux, tests)
# ---------------------------------------------------------------------------

DEMO_OC_INJECT = [{"target": "core", "above": 135, "mode": "reset", "after": 27},
                  {"target": "mem", "above": 400, "mode": "artifacts", "after": 19}]


class OcSimDevice(object):
    """RTX 4060 Laptop as seen through NVML. Faults are driven by the scan load (one tick = one simulated second):
    inject = [{"target": "core"|"mem", "above": MHz, "mode": "reset"|"artifacts"|"nvml"|"temp"|"collapse"|"load_died"|
    "drop"|"notemp", "after": ticks}]: a step whose offset is above `above` fails `after` ticks into the step.
    "drop" = a driver reset that only shows as the offsets going back to 0; "notemp" = no temperature reading.
    mem_clock_factor: reported memory clock change per displayed MHz written (1 = OC_MEM_NVML_FACTOR is right)."""
    sim = True

    def __init__(self, inject=None, seed=None, supported=(True, True)):
        self.core = 0
        self.mem = 0
        self.loaded = False
        self.inject = list(DEMO_OC_INJECT if inject is None else inject)
        self.rng = random.Random(seed)
        self.supported = tuple(supported)
        self.resets = []
        self.ticks = 0                 # load ticks at the current offsets
        self.temp = 47.0
        self.nvml_dead = False
        self.forced_temp = None
        self.collapse = False
        self.no_temp = False
        self.mem_clock_factor = 1.0
        self.writes = []
        self.on_tick = None            # tests: callback(dev, tick)
        self.range = {"core_min": -1000, "core_max": 1000, "mem_min": -1000, "mem_max": 3000}

    def probe(self, force=False):
        c, m = self.supported
        out = {"core": bool(c), "mem": bool(m), "method": "nvml_clock_offsets" if (c or m) else None,
               "reason": None, "range": dict(self.range), "codes": {}}
        if not (c and m):
            out["reason"] = oc_reason_unsupported(NVML_ERR_NOT_SUPPORTED, partial=bool(c or m))
        return out

    def mark_unsupported(self, code):
        self.supported = (False, False)

    def info(self):
        return {"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "driver": "592.82", "vbios": "95.07.3B.00.4C",
                "pstate": "P0" if self.loaded else "P8"}

    def get_offsets(self):
        if self.nvml_dead:
            raise OcDevError("nvmlDeviceGetClockOffsets", NVML_ERR_GPU_LOST)
        return self.core, self.mem

    def set_offsets(self, core, mem):
        r = self.range
        if not (r["core_min"] <= core <= r["core_max"] and r["mem_min"] <= mem <= r["mem_max"]):
            raise OcDevError("nvmlDeviceSetClockOffsets", 2)
        if (core and not self.supported[0]) or (mem and not self.supported[1]):
            raise OcDevError("nvmlDeviceSetClockOffsets", NVML_ERR_NOT_SUPPORTED)
        self.nvml_dead = False          # a write after a reset: the driver came back (TDR recovery)
        self.collapse = False
        self.forced_temp = None
        self.no_temp = False
        if (int(core), int(mem)) != (self.core, self.mem):
            self.ticks = 0
        self.core, self.mem = int(core), int(mem)
        self.writes.append((self.core, self.mem))

    def reopen(self):
        return self

    def close(self):
        pass

    def load_tick(self):
        """Called once per scan tick by the simulated load. Returns a load-side failure code or None."""
        self.ticks += 1
        if self.on_tick:
            self.on_tick(self, self.ticks)
        for f in self.inject:
            val = self.core if f.get("target", "core") == "core" else self.mem
            if val > f.get("above", 10 ** 6) and self.ticks >= f.get("after", 8):
                mode = f.get("mode", "reset")
                if mode == "reset":
                    self.resets.append(time.time() - 0.001)
                    self.core, self.mem = 0, 0          # a TDR drops the offsets
                    return "load_lost"
                if mode == "drop":
                    self.core, self.mem = 0, 0          # silent TDR: no event, the offsets are just gone
                elif mode == "notemp":
                    self.no_temp = True
                elif mode == "nvml":
                    self.nvml_dead = True
                elif mode == "temp":
                    self.forced_temp = 89.0
                elif mode == "collapse":
                    self.collapse = True
                elif mode in ("artifacts", "load_died"):
                    return mode
        return None

    def telemetry(self):
        if self.nvml_dead:
            raise OcDevError("nvmlDeviceGetClockInfo", NVML_ERR_GPU_LOST)
        r = self.rng
        if self.loaded:
            target = 73.0 + self.core / 45.0 + self.mem / 250.0
            self.temp += (target - self.temp) * 0.12 + r.uniform(-0.4, 0.4)
            clk = 2505 + self.core * 0.93 + r.uniform(-18, 12)
            if self.collapse:
                clk = 645 + r.uniform(-20, 20)
            pw = 116.0 + self.core * 0.05 + r.uniform(-4, 3)
            out = {"core_clock_mhz": int(clk), "mem_clock_mhz": int(8001 + self.mem * self.mem_clock_factor), "power_w": round(pw, 1),
                   "util_pct": int(r.uniform(97, 100)), "pstate": "P0",
                   "throttle": ["sw_power_cap"] if pw > 117 else []}
        else:
            self.temp += (48.0 - self.temp) * 0.05 + r.uniform(-0.3, 0.3)
            out = {"core_clock_mhz": int(r.choice((210, 210, 345, 540))), "mem_clock_mhz": 405,
                   "power_w": round(r.uniform(7.5, 11.5), 1), "util_pct": int(r.uniform(1, 7)), "pstate": "P8",
                   "throttle": ["idle"]}
        t = self.forced_temp if self.forced_temp is not None else self.temp
        out.update({"temp_c": None if self.no_temp else int(round(t)), "hotspot_c": None, "fan_pct": None, "power_limit_w": 140.0,
                    "margin_c": int(round(87 - t))})
        return out

    def driver_resets_since(self, since_epoch):
        return len([t for t in self.resets if t >= since_epoch])


def oc_dev():
    with _OC_LOCK:
        if _OC["dev"] is None:
            if DEMO or not IS_WIN:
                _OC["dev"] = OcSimDevice()
            elif DRY_RUN:
                _OC["dev"] = OcDryDevice()
            else:
                _OC["dev"] = OcNvmlDevice()
        return _OC["dev"]


# ---------------------------------------------------------------------------
# Journal integration: dedicated kind "gpu_oc" (value {"core_mhz", "mem_mhz"}). 25_journal dispatches reads and
# writes through module-level functions; they are wrapped here for this kind only (every other kind is untouched).
# The wrap happens before the DRY_RUN simulation store, so the simulated device is the single source of truth.
# ---------------------------------------------------------------------------

def _oc_journal_read(op):
    try:
        c, m = oc_dev().get_offsets()
        return True, {"core_mhz": int(c), "mem_mhz": int(m)}
    except Exception as e:
        log("oc: offset read failed: %s" % e, level="warn")
        return False, None


def _oc_journal_write(op, value):
    v = value or {}
    try:
        c, m = int(v.get("core_mhz") or 0), int(v.get("mem_mhz") or 0)
    except (TypeError, ValueError, AttributeError):
        return False, "bad offset value"
    dev = oc_dev()
    lim = oc_effective_limits((dev.probe() or {}).get("range"))
    refused = None
    if not (lim["core_min"] <= c <= lim["core_max"] and lim["mem_min"] <= m <= lim["mem_max"]):
        # Outside VOLT's limits. Allowed only when it is exactly the "before" of a gpu_oc journal entry (putting back
        # an offset another tool had set). Anything else: VOLT's own offset must not stay on, so write stock.
        befores = [e.get("before") for e in journal_entries() if e.get("kind") == OC_KIND]
        if {"core_mhz": c, "mem_mhz": m} not in befores:
            refused = "outside VOLT's hard limits (%+d/%+d); wrote stock instead" % (c, m)
            c, m = 0, 0
    try:
        dev.set_offsets(c, m)
        oc_state_write(c, m, "write")
        return (False, refused) if refused else (True, "")
    except OcDevError as e:
        if e.code in (NVML_ERR_NOT_SUPPORTED, NVML_ERR_NO_PERMISSION):
            dev.mark_unsupported(e.code)
        if e.code in NVML_ERR_FATAL:
            try:                                   # after a driver reset the handle may be stale: once more
                dev.reopen()
                dev.set_offsets(c, m)
                oc_state_write(c, m, "write")
                return (False, refused) if refused else (True, "")
            except Exception as e2:
                return False, str(e2)
        return False, str(e)


_oc_prev_jr_read_raw = _jr_read_raw
_oc_prev_jr_write = _jr_write
_oc_prev_journal_target_text = journal_target_text
_oc_prev_journal_fmt_value = journal_fmt_value


def _jr_read_raw(kind, op, key):  # noqa: F811  (wraps 25_journal for kind gpu_oc)
    if kind == OC_KIND:
        return _oc_journal_read(op)
    return _oc_prev_jr_read_raw(kind, op, key)


def _jr_write(kind, op, value, before=None):  # noqa: F811
    if kind == OC_KIND:
        return _oc_journal_write(op, value)
    return _oc_prev_jr_write(kind, op, value, before)


def journal_target_text(kind, op):  # noqa: F811
    if kind == OC_KIND:
        return "NVML GPU clock offsets (GPU %s)" % ((op or {}).get("gpu", 0),)
    return _oc_prev_journal_target_text(kind, op)


def journal_fmt_value(kind, op, value):  # noqa: F811
    if kind == OC_KIND and isinstance(value, dict):
        c, m = value.get("core_mhz") or 0, value.get("mem_mhz") or 0
        return L("core %+d MHz, memory %+d MHz" % (c, m), "núcleo %+d MHz, memória %+d MHz" % (c, m))
    return _oc_prev_journal_fmt_value(kind, op, value)


def oc_entries(sources=(OC_SRC_APPLY, OC_SRC_SCAN)):
    """Applied (active) gpu_oc journal entries of the given sources, oldest first."""
    return [e for e in journal_entries() if e.get("kind") == OC_KIND and e.get("status") == "applied"
            and e.get("source") in sources]


def oc_keep_until_reboot():
    return bool(settings_get("oc_keep_until_reboot", False))


def oc_sync_keep():
    """Keep the journal's temporary flag of applied offsets in line with the keep-until-reboot setting
    (temporary entries are undone by journal_cleanup_temporary at shutdown and at the next start)."""
    want_temp = not oc_keep_until_reboot()
    for e in oc_entries((OC_SRC_APPLY,)):
        if bool(e.get("temporary")) != want_temp:
            _jr_status(e["id"], "applied", result="keep_off" if want_temp else "keep_until_reboot",
                       extra={"temporary": want_temp})


def _oc_close_entry(eid, result):
    if eid and (journal_get(eid) or {}).get("status") == "applied":
        _jr_status(eid, "reverted", result=result, extra={"reverted_when": now_iso()})


def _oc_label(core, mem):
    return L("GPU offset: core %+d MHz, memory %+d MHz" % (core, mem),
             "Offset da GPU: núcleo %+d MHz, memória %+d MHz" % (core, mem))


def _oc_revert_all(sources=(OC_SRC_APPLY, OC_SRC_SCAN)):
    ids = [e["id"] for e in oc_entries(sources)]
    return journal_revert_ids(ids, force=True) if ids else []


def oc_apply(core, mem, source=OC_SRC_APPLY):
    """Apply offsets through the journal (previous VOLT offsets are undone first). Returns the journal result."""
    with _OC_LOCK:
        dev = oc_dev()
        lim = oc_effective_limits((dev.probe() or {}).get("range"))
        oc_check_limits(core, mem, lim)
        rev = _oc_revert_all((OC_SRC_APPLY,))
        bad = [r for r in rev if r.get("result") == "failed"]
        if bad:
            raise ApiError(409, L("Could not undo the previous offset first, so nothing new was applied.",
                                  "Não consegui desfazer o offset anterior, então nada novo foi aplicado."),
                           json.dumps(bad, default=str)[:300])
        res = journal_apply_op(OC_KIND, {"gpu": 0, "boot": oc_boot_epoch()}, {"core_mhz": core, "mem_mhz": mem},
                               source, label_l=_oc_label(core, mem), temporary=not oc_keep_until_reboot())
        try:
            _jr_after_change()
        except Exception:
            pass
        log("oc: apply core %+d mem %+d -> %s" % (core, mem, res.get("status")))
        return res


# ---------------------------------------------------------------------------
# Loads for the scan
# ---------------------------------------------------------------------------

class OcSimLoad(object):
    def __init__(self, dev):
        self.dev = dev

    def start(self, job, total_s):
        self.dev.loaded = True
        return True, None

    def adapt(self, tel):
        pass

    def poll(self):
        return self.dev.load_tick()

    def stop(self):
        self.dev.loaded = False


class OcWebglLoad(object):
    """The stress module's WebGL2 GPU page (own Edge window, adaptive load, exact integer checks) as the scan load."""

    def __init__(self):
        self.st = None
        self.rec = None
        self.limits = {}
        self.errs = 0

    def start(self, job, total_s):
        self.rec = _stress_new_record("gpu", int(total_s), {})
        st = _stress_gpu_start(job, self.rec, int(total_s), {"gpu_load": "auto"})
        if not st:
            notes = self.rec.get("notes") or []
            return False, (notes[-1] if notes else OC_REASONS["load_failed"])
        self.st = st
        try:
            self.limits = _stress_nv_limits() or {}
        except Exception:
            self.limits = {}
        t_end = time.time() + 20
        while time.time() < t_end and not (st.get("last") or {}).get("warm"):
            if job_cancelled(job) or st.get("fatal") or st.get("lost"):
                break
            time.sleep(0.5)
        self.errs = safe_int((st.get("last") or {}).get("int_confirmed"), 0) or 0
        return True, None

    def adapt(self, tel):
        if not self.st:
            return
        bits = 0
        for bit, name in OC_THROTTLE_BITS:
            if name in (tel.get("throttle") or []):
                bits |= bit
        s = {"gpu_power_w": tel.get("power_w"), "gpu_temp": tel.get("temp_c"), "gpu_clock": tel.get("core_clock_mhz"),
             "gpu_power_limit_w": tel.get("power_limit_w"), "gpu_reasons": bits}
        try:
            _stress_gpu_adapt(self.st, s, self.limits, time.time())
        except Exception:
            pass

    def poll(self):
        st = self.st
        if not st:
            return "load_died"
        with _STRESS_LOCK:
            last = dict(st.get("last") or {})
            lost, fatal = st.get("lost"), st.get("fatal")
        if lost:
            return "load_lost"
        if fatal:
            return "load_died"
        if time.time() - (last.get("at") or 0) > 15:
            return "load_died"
        errs = safe_int(last.get("int_confirmed"), 0) or 0
        if errs > self.errs:
            self.errs = errs
            return "artifacts"
        if last.get("visible") is False or last.get("focused") is False:
            return "no_load_soft"
        return None

    def stop(self):
        if self.st:
            try:
                _stress_gpu_finish(self.st, self.rec)
            except Exception:
                log_exc("oc: gpu load finish")
            self.st = None
        try:
            stress_cleanup_temporary(own_only=True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Scan engine
# ---------------------------------------------------------------------------

def oc_scan_result(steps, target, other, step, margin_steps=OC_MARGIN_STEPS):
    """Last offset that passed (stopping at the first step that did not) minus margin_steps steps, never below 0.
    None when even the stock baseline did not pass."""
    ok = []
    failed_at = None
    for s in steps:
        if s.get("ok"):
            ok.append(s["offset"])
        else:
            if s.get("ok") is False:
                failed_at = s["offset"]
            break
    if not ok:
        return None
    last = max(ok)
    val = max(0, last - margin_steps * step)
    core, mem = (val, other) if target == "core" else (other, val)
    return {"core_mhz": core, "mem_mhz": mem, "margin": margin_steps * step, "last_stable": last,
            "failed_at": failed_at, "target": target}


_OC_SCAN_KEYS = ("running", "job_id", "target", "steps", "result", "seconds_per_step", "outcome", "reason",
                 "reason_text", "started", "ended", "step_now", "plan", "pre", "restored", "restored_to",
                 "mem_unit_check", "load_note")


def _oc_scan_public(sc):
    if not sc:
        return {"running": False, "job_id": None, "target": None, "steps": [], "result": None}
    return {k: copy.deepcopy(sc.get(k)) for k in _OC_SCAN_KEYS}


def _oc_emit(tel=None, cur=None):
    sc = _OC.get("scan")
    emit("oc", {"live": tel, "current": {"core_mhz": cur[0], "mem_mhz": cur[1]} if cur else None,
                "scan": _oc_scan_public(sc)})


def _oc_scan_set(sc, core, mem):
    """Move to one scan point. Write-ahead: the journal entry's target is updated before the driver write.
    Returns None or a failure code."""
    val = {"core_mhz": int(core), "mem_mhz": int(mem)}
    if sc.get("eid") is None:
        res = journal_apply_op(OC_KIND, {"gpu": 0, "boot": oc_boot_epoch(), "scan": True}, val, OC_SRC_SCAN,
                               label_l=L("GPU stability scan (temporary)",
                                         "Varredura de estabilidade da GPU (temporária)"),
                               temporary=True)
        if res.get("status") == "applied":
            sc["eid"] = res["entry"]
            return None
        if res.get("status") == "already":
            return None
        return "write"
    _jr_status(sc["eid"], "applied", result="scan_step", extra={"after": val})
    ok, err = _jr_write(OC_KIND, {}, val)
    if not ok:
        log("oc: scan write failed: %s" % err, level="warn")
        return "write"
    rok, now = _jr_read_raw(OC_KIND, {}, OC_KIND)
    if not rok or now != val:
        return "readback"
    return None


def _oc_run_step(job, sc, dev, load, off, secs, tick_s, baseline_clk, prog, expect=None):
    rec = {"offset": off, "ok": None, "seconds": 0, "temp_c": None, "clock_mhz": None, "power_w": None,
           "mem_clock_mhz": None, "reason": None}
    t0 = time.time()
    clocks, mclocks, powers, temps = [], [], [], []
    low_clk = idle = soft = no_temp = 0
    fail = None
    last_emit = 0.0
    sc["step_now"] = {"offset": off, "t": 0, "seconds": secs}
    for i in range(1, secs + 1):
        if job_cancelled(job) or _OC.get("shutdown"):
            fail = "cancelled"
            break
        time.sleep(tick_s)
        f = load.poll()
        tel = None
        try:
            tel = dev.telemetry()
        except OcDevError as e:
            log("oc: scan NVML error at %+d: %s" % (off, e), level="warn")
            fail = "nvml"
        if tel is not None:
            load.adapt(tel)
            c, mc, p, t, u = (tel.get("core_clock_mhz"), tel.get("mem_clock_mhz"), tel.get("power_w"),
                              tel.get("temp_c"), tel.get("util_pct"))
            if c is not None:
                clocks.append(c)
            if mc is not None:
                mclocks.append(mc)
            if p is not None:
                powers.append(p)
            if t is not None:
                temps.append(t)
                no_temp = 0
            else:
                no_temp += 1               # the temperature guard is blind: never keep loading the card like that
                if fail is None and no_temp >= OC_NO_TEMP_TICKS:
                    fail = "nvml"
            if fail is None and t is not None and t > OC_TEMP_ABORT_C:
                fail = "temp"
            mg = tel.get("margin_c")
            if fail is None and ((mg is not None and mg <= OC_MARGIN_MIN_C and (t or 0) >= 70)
                                 or "hw_thermal" in (tel.get("throttle") or [])):
                fail = "hotspot"
            warm = i > 5
            if warm and baseline_clk and c is not None and (u or 0) >= 60 and c < 0.6 * baseline_clk:
                low_clk += 1
                if fail is None and low_clk >= 3:
                    fail = "clock_collapse"
            else:
                low_clk = 0
            idle = idle + 1 if (warm and u is not None and u < 25) else 0
            if fail is None and idle >= 8:
                fail = "no_load"
        if fail is None and f:
            if f == "no_load_soft":
                soft += 1
                if soft >= 10:
                    fail = "no_load"
            else:
                fail = f
        if fail is None and (i % OC_RESET_CHECK_EVERY == 0 or i == secs):
            if expect is not None:
                # a driver reset (TDR) drops the offsets; the event log can lag or be unreadable, the driver cannot
                try:
                    if tuple(int(x) for x in dev.get_offsets()) != tuple(expect):
                        fail = "driver_reset"
                except OcDevError as e:
                    log("oc: scan offset read failed at %+d: %s" % (off, e), level="warn")
                    fail = "nvml"
            if fail is None and dev.driver_resets_since(t0):
                fail = "driver_reset"
        rec["seconds"] = i
        sc["step_now"] = {"offset": off, "t": i, "seconds": secs}
        if tel is not None and (time.time() - last_emit >= 0.9 or fail):
            last_emit = time.time()
            _oc_emit(tel, None)
        prog(i)
        if fail:
            break
    if fail == "load_lost" and dev.driver_resets_since(t0):
        fail = "driver_reset"        # a lost WebGL context confirmed by the event log
    rec["clock_mhz"] = int(statistics.median(clocks)) if clocks else None
    rec["mem_clock_mhz"] = int(statistics.median(mclocks)) if mclocks else None
    rec["power_w"] = round(sum(powers) / len(powers), 1) if powers else None
    rec["temp_c"] = max(temps) if temps else None
    if fail == "cancelled":
        rec["ok"], rec["reason"] = None, "cancelled"
    elif fail:
        rec["ok"], rec["reason"] = False, fail
    else:
        rec["ok"] = True
    return rec


def oc_scan_engine(job, target, seconds, dev, load, tick_s=1.0, margin_steps=OC_MARGIN_STEPS):
    """Stepwise search on one axis while the other stays where it was. Stock baseline first, then +1 step at a time
    up to the hard limit. Returns the public scan state."""
    if target not in ("core", "mem"):
        raise ApiError(400, L("target must be core or mem", "target precisa ser core ou mem"))
    p = dev.probe() or {}
    lim = oc_effective_limits(p.get("range"))
    step = lim["step_core"] if target == "core" else lim["step_mem"]
    top = lim["core_max"] if target == "core" else lim["mem_max"]
    pre = tuple(int(x) for x in dev.get_offsets())
    other = pre[1] if target == "core" else pre[0]
    plan = [0] + [step * k for k in range(1, int(top // step) + 1)]
    secs_list = [min(seconds, OC_BASELINE_MAX_S) if o == 0 else seconds for o in plan]
    total = float(sum(secs_list))
    sc = {"running": True, "job_id": (job or {}).get("id"), "target": target, "seconds_per_step": seconds,
          "steps": [], "result": None, "outcome": None, "reason": None, "started": now_iso(), "ended": None,
          "step_now": None, "plan": plan, "pre": {"core_mhz": pre[0], "mem_mhz": pre[1]}, "eid": None,
          "mem_unit_check": None, "force_stock": False}
    with _OC_LOCK:
        prev = _OC.get("scan")
        if prev and prev.get("force_stock") and prev.get("job_id") == sc["job_id"]:
            sc["force_stock"] = True        # reset / shutdown hit while the job was still queued
        _OC["scan"] = sc
    done = [0.0]
    axis_pt = "núcleo" if target == "core" else "memória"

    def prog(i):
        cur = sc.get("step_now") or {}
        pct = 2 + 96 * (done[0] + i) / max(1.0, total)
        job_progress(job, pct, L("Testing %s %+d MHz (%d/%d s)" % (target, cur.get("offset", 0), i, cur.get("seconds", 0)),
                                 "Testando %s %+d MHz (%d/%d s)" % (axis_pt, cur.get("offset", 0), i,
                                                                    cur.get("seconds", 0))))

    outcome, reason = "complete", None
    started = False
    try:
        job_progress(job, 1, L("Starting the GPU load", "Iniciando a carga na GPU"))
        started = True
        ok, why = load.start(job, total + 30)
        if not ok:
            outcome, reason = "error", "load_failed"
            sc["load_note"] = why
        else:
            baseline = None
            for off, secs in zip(plan, secs_list):
                if job_cancelled(job) or _OC.get("shutdown"):
                    outcome, reason = "cancelled", "cancelled"
                    break
                core, mem = (off, other) if target == "core" else (other, off)
                core, mem = oc_clamp_offsets(core, mem, lim)
                err = _oc_scan_set(sc, core, mem)
                if err:
                    sc["steps"].append({"offset": off, "ok": False, "seconds": 0, "temp_c": None, "clock_mhz": None,
                                        "power_w": None, "mem_clock_mhz": None, "reason": err})
                    outcome, reason = "failed", err
                    break
                rec = _oc_run_step(job, sc, dev, load, off, secs, tick_s, baseline, prog, expect=(core, mem))
                done[0] += secs
                sc["steps"].append(rec)
                if off == 0 and rec.get("ok"):
                    baseline = rec.get("clock_mhz")
                    sc["baseline_mem_clock"] = rec.get("mem_clock_mhz")
                if target == "mem" and off and rec.get("ok") and sc.get("mem_unit_check") is None:
                    # first memory rung: does the clock move by what VOLT thinks it wrote (OC_MEM_NVML_FACTOR)?
                    b, m = sc.get("baseline_mem_clock"), rec.get("mem_clock_mhz")
                    seen = (m - b) if (b and m) else None
                    ratio = round(seen / float(off), 2) if seen is not None else None
                    uok = ratio is not None and OC_MEM_UNIT_RANGE[0] <= ratio <= OC_MEM_UNIT_RANGE[1]
                    sc["mem_unit_check"] = {"offset": off, "measured_delta_mhz": seen, "ratio": ratio, "ok": uok,
                                            "at": now_iso(), "factor": OC_MEM_NVML_FACTOR}
                    oc_mem_unit_store(sc["mem_unit_check"], dev)
                    if not uok:
                        rec["ok"], rec["reason"] = False, "unit"
                if rec["ok"] is None:
                    outcome, reason = "cancelled", "cancelled"
                    break
                if not rec["ok"]:
                    outcome = "failed" if rec["reason"] in OC_FAIL_REASONS else "aborted"
                    reason = rec["reason"]
                    break
    except Exception as e:
        log_exc("oc scan")
        outcome, reason = "error", "error"
        sc["error"] = str(e)[:200]
    finally:
        if started:
            try:
                load.stop()
            except Exception:
                log_exc("oc: load stop")
        # Put the card back. Stock after any failure / abort / error, after a reset or shutdown (force_stock) and when
        # the scan's own journal entry was undone by someone else meanwhile; otherwise the pre-scan values (cancel or
        # a full pass). Every write here is journaled: the scan entry's target is moved first (write-ahead).
        eid = sc.get("eid")
        ent = journal_get(eid) if eid else None
        entry_live = bool(ent and ent.get("status") == "applied")
        stock = (outcome in ("failed", "aborted", "error") or bool(sc.get("force_stock")) or bool(_OC.get("shutdown"))
                 or bool(eid and not entry_live))
        back = (0, 0) if stock else pre
        want = {"core_mhz": back[0], "mem_mhz": back[1]}
        restored = False
        if entry_live:
            _jr_status(eid, "applied", result="scan_restore", extra={"after": want})
        if entry_live or stock:
            for _attempt in range(3):
                ok, _err = _jr_write(OC_KIND, {}, want)
                rok, now = _jr_read_raw(OC_KIND, {}, OC_KIND)
                if ok and rok and now == want:
                    restored = True
                    break
                time.sleep(min(1.0, tick_s * 4))
        else:
            rok, now = _jr_read_raw(OC_KIND, {}, OC_KIND)     # the scan never wrote: nothing to put back
            restored = bool(rok and now == want)
        if restored:
            _oc_close_entry(eid, "scan_end_stock" if back == (0, 0) else "scan_end")
            if back == (0, 0):
                for e in oc_entries((OC_SRC_APPLY,)):
                    _oc_close_entry(e["id"], "scan_failed_stock")
        else:
            if entry_live:
                rok, now = _jr_read_raw(OC_KIND, {}, OC_KIND)
                if rok and now:
                    _jr_status(eid, "applied", result="scan_restore_failed", extra={"after": now})
            log("oc: could not restore offsets after the scan; journal entry kept for undo", level="error")
        if sc.get("mem_unit_check"):
            log("oc: mem unit check %s" % sc["mem_unit_check"])
        sc["restored"] = restored
        sc["restored_to"] = want
        sc["result"] = (oc_scan_result(sc["steps"], target, other, step, margin_steps)
                        if outcome != "error" and reason != "unit" else None)
        sc["outcome"], sc["reason"] = outcome, reason
        sc["reason_text"] = OC_REASONS.get(reason) if reason else None
        sc["running"] = False
        sc["step_now"] = None
        sc["ended"] = now_iso()
        _oc_scan_save(sc)
        try:
            _jr_after_change()
        except Exception:
            pass
        _oc_emit(None, back)
        log("oc: scan %s %s (%s) result %s" % (target, outcome, reason, sc["result"]))
    return _oc_scan_public(sc)


def oc_mem_unit_store(check, dev=None):
    """Keep the result of the memory unit check (first memory rung of a scan) for this GPU + driver."""
    try:
        info = (dev.info() if dev is not None else {}) or {}
    except Exception:
        info = {}
    rec = dict(check or {})
    rec.update({"gpu": info.get("name"), "driver": info.get("driver")})
    try:
        write_json(OC_UNIT_FILE, rec)
    except Exception:
        log_exc("oc: unit check save")
    log("oc: memory unit check %s" % rec, level="info" if rec.get("ok") else "warn")


def oc_mem_unit_check():
    d = read_json(OC_UNIT_FILE, None)
    return d if isinstance(d, dict) else None


def oc_mem_unit_ok(dev=None):
    """Memory offsets may be applied only after a stored passing unit check (same driver). DEMO / dry run: always."""
    if DEMO or DRY_RUN:
        return True
    d = oc_mem_unit_check()
    if not (d and d.get("ok")):
        return False
    try:
        drv = ((dev or oc_dev()).info() or {}).get("driver")
    except Exception:
        drv = None
    return not (drv and d.get("driver") and drv != d.get("driver"))


def oc_mem_unit_reason():
    d = oc_mem_unit_check()
    if d and d.get("ok") is False:
        return L("Memory tuning is off: the unit check failed (the memory clock moved %sx the offset). Run the "
                 "automatic memory search again after a driver update." % (d.get("ratio"),),
                 "Ajuste de memória desligado: a checagem de unidade falhou (o clock da memória mudou %sx o offset). "
                 "Rode a busca automática da memória de novo depois de atualizar o driver." % (d.get("ratio"),))
    return L("Run the automatic memory search first: its first rung checks that the memory offset unit is right on "
             "this driver. Until then only the core can be tuned by hand.",
             "Rode a busca automática da memória primeiro: o primeiro degrau confere se a unidade do offset de memória "
             "está certa neste driver. Até lá só o núcleo pode ser ajustado à mão.")


def _oc_scan_save(sc):
    try:
        data = read_json(OC_SCAN_FILE, {}) or {}
        data[sc["target"]] = _oc_scan_public(sc)
        data["last"] = sc["target"]
        write_json(OC_SCAN_FILE, data)
    except Exception:
        log_exc("oc: scan save")


def _oc_scan_running():
    """True while a scan job is queued or running (a job cancelled while still queued never runs its function)."""
    sc = _OC.get("scan")
    if not (sc and sc.get("running")):
        return False
    j = job_get(sc.get("job_id")) if sc.get("job_id") else None
    if sc.get("job_id") and (j is None or j.get("status") not in ("queued", "running")) and sc.get("plan") is None:
        sc["running"] = False
        sc["outcome"] = sc.get("outcome") or "cancelled"
        return False
    return True


def oc_scan_last():
    if _OC.get("scan"):
        _oc_scan_running()
        return _oc_scan_public(_OC["scan"])
    data = read_json(OC_SCAN_FILE, {}) or {}
    last = data.get(data.get("last") or "")
    if isinstance(last, dict):
        last["running"] = False
        return last
    return _oc_scan_public(None)


def _oc_stop_scan(timeout=OC_STOP_WAIT_S):
    """Reset / shutdown: tell a running scan to end at stock, cancel it and wait until its finally has put the card
    back (journaled). True when no scan is running any more."""
    sc = _OC.get("scan")
    if not (sc and sc.get("running")):
        return True
    t_end = time.time() + timeout
    while True:
        sc = _OC.get("scan")
        if sc:
            sc["force_stock"] = True
            if sc.get("running") and sc.get("job_id"):
                job_cancel(sc["job_id"])
        if not _oc_scan_running():
            return True
        if time.time() >= t_end:
            log("oc: scan did not stop within %.0f s" % timeout, level="warn")
            return False
        time.sleep(0.05)


def oc_scan_job(job, target, seconds):
    dev = oc_dev()
    sim = getattr(dev, "sim", False)
    load = OcSimLoad(dev) if sim else OcWebglLoad()
    return oc_scan_engine(job, target, seconds, dev, load, tick_s=OC_DEMO_TICK_S if sim else 1.0)


# ---------------------------------------------------------------------------
# Status, live ticker, lifetime
# ---------------------------------------------------------------------------

def _oc_live(dev):
    try:
        t = dev.telemetry()
        t.setdefault("hotspot_c", None)
        return t
    except Exception:
        pass
    try:
        s = sensors_sample() or {}
    except Exception:
        s = {}
    return {"core_clock_mhz": s.get("gpu_clock"), "mem_clock_mhz": s.get("gpu_mem_clock"), "temp_c": s.get("gpu_temp"),
            "hotspot_c": s.get("gpu_hotspot"), "power_w": s.get("gpu_power_w"),
            "power_limit_w": s.get("gpu_power_limit_w"), "util_pct": s.get("gpu_util"), "fan_pct": None,
            "throttle": list(s.get("gpu_reasons") or []), "pstate": s.get("gpu_pstate"), "margin_c": None,
            "source": "sensors"}


def oc_profile():
    p = read_json(OC_PROFILE_FILE, None)
    return p if isinstance(p, dict) and "core_mhz" in p else None


def oc_touch():
    """The OC page is open: keep the 1 s 'oc' SSE ticker alive for OC_LIVE_IDLE_S more seconds."""
    _OC["interest"] = time.time()
    _oc_ticker_start()


def oc_status():
    dev = oc_dev()
    p = dev.probe() or {}
    lim = oc_effective_limits(p.get("range"))
    try:
        cur = dev.get_offsets()
        current = {"core_mhz": int(cur[0]), "mem_mhz": int(cur[1])}
    except Exception:
        current = {"core_mhz": None, "mem_mhz": None}
    oc_state_sync(current)
    try:
        oc_sync_keep()
    except Exception:
        log_exc("oc: keep sync")
    keep = oc_keep_until_reboot()
    applied = None
    ents = oc_entries((OC_SRC_APPLY,))
    if ents:
        e = ents[-1]
        a = e.get("after") or {}
        applied = {"core_mhz": a.get("core_mhz"), "mem_mhz": a.get("mem_mhz"), "since": e.get("when"),
                   "journal_id": e["id"], "keep_until_reboot": not e.get("temporary")}
    warnings = []
    if DEMO:
        warnings.append(L("Demo: simulated RTX 4060 Laptop, nothing on this PC is changed.",
                          "Demo: RTX 4060 Laptop simulada, nada neste PC é alterado."))
    elif DRY_RUN:
        warnings.append(L("Simulation mode: offsets are only pretended, the driver is not touched.",
                          "Modo simulação: os offsets são só simulados, o driver não é tocado."))
    if IS_WIN and not DRY_RUN and not _jr_is_admin():
        warnings.append(L("VOLT is not running as administrator: NVIDIA only lets an administrator change clocks.",
                          "O VOLT não está como administrador: a NVIDIA só deixa administrador mudar clocks."))
    if keep:
        warnings.append(L("Keep until reboot is ON: offsets stay after VOLT closes and are gone after a restart.",
                          "Manter até reiniciar está LIGADO: os offsets ficam depois de fechar o VOLT e somem ao reiniciar."))
    foreign = bool(current["core_mhz"] or current["mem_mhz"]) and not ents and not oc_entries((OC_SRC_SCAN,))
    if foreign:
        warnings.append(L("An offset is active that VOLT did not set (MSI Afterburner, NVIDIA App or similar). "
                          "Use only one overclocking tool at a time.",
                          "Há um offset ativo que não foi o VOLT que colocou (MSI Afterburner, NVIDIA App ou parecido). "
                          "Use só uma ferramenta de overclock por vez."))
    warnings.append(L("Laptop GPU: the power limit belongs to HP's firmware and Dynamic Boost. VOLT only reads it; "
                      "an offset raises clocks only where power and temperature allow.",
                      "GPU de notebook: o limite de potência é do firmware da HP e do Dynamic Boost. O VOLT só lê; "
                      "o offset só sobe o clock onde potência e temperatura deixam."))
    mem_apply = oc_mem_unit_ok(dev)
    mem_block = None
    if p.get("mem") and not mem_apply:
        mem_block = oc_mem_unit_reason()
        warnings.append(mem_block)
    live = _oc_live(dev)
    info = dev.info() or {}
    if live.get("pstate"):
        info["pstate"] = live.get("pstate")
    oc_touch()
    model = oc_estimate_model()
    est_at = current if current.get("core_mhz") is not None else {"core_mhz": 0, "mem_mhz": 0}
    return {"zones": oc_zones(lim), "estimate": {"model": model,
                                                 "current": oc_estimate(est_at["core_mhz"], est_at["mem_mhz"], model)},
            "measured": oc_measured(),
            "supported": {"core": bool(p.get("core")), "mem": bool(p.get("mem")), "reason": p.get("reason"),
                          "method": p.get("method"), "mem_apply": bool(p.get("mem")) and mem_apply,
                          "mem_reason": mem_block, "mem_unit_check": oc_mem_unit_check()},
            "gpu": {"name": info.get("name"), "driver": info.get("driver"), "vbios": info.get("vbios"),
                    "pstate": info.get("pstate")},
            "current": current, "stock": {"core_mhz": 0, "mem_mhz": 0}, "limits": lim,
            "driver_range": p.get("range"), "applied": applied, "profile": oc_profile(), "scan": oc_scan_last(),
            "live": live, "warnings": warnings, "foreign_offset": foreign, "keep_until_reboot": keep,
            "mode": "until_reboot" if keep else "until_close",
            "units": {"mem": "reported_clock_mhz", "mem_driver_factor": OC_MEM_NVML_FACTOR,
                      "note": L("Memory offsets are shown as the change of the memory clock NVML reports (same as MSI "
                                "Afterburner). The driver stores twice this value.",
                                "Offsets de memória aparecem como a mudança do clock de memória que o NVML mostra (igual "
                                "ao MSI Afterburner). O driver guarda o dobro desse valor.")},
            "guards": {"temp_abort_c": OC_TEMP_ABORT_C, "margin_min_c": OC_MARGIN_MIN_C,
                       "margin_steps": OC_MARGIN_STEPS, "confirm": OC_CONFIRM},
            "sim": bool(getattr(dev, "sim", False))}


def _oc_ticker_loop():
    while not _OC.get("shutdown"):
        time.sleep(1.0)
        sc = _OC.get("scan")
        scanning = bool(sc and sc.get("running"))
        if not scanning and time.time() - _OC.get("interest", 0) > OC_LIVE_IDLE_S:
            break
        if scanning:
            continue                        # the scan engine emits its own ticks
        try:
            dev = oc_dev()
            tel = _oc_live(dev)
            try:
                cur = dev.get_offsets()
            except Exception:
                cur = None
            _oc_emit(tel, cur)
        except Exception:
            log_exc("oc ticker")
            break
    with _OC_LOCK:
        if _OC.get("ticker") is threading.current_thread():
            _OC["ticker"] = None


def _oc_ticker_start():
    with _OC_LOCK:
        t = _OC.get("ticker")
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_oc_ticker_loop, name="volt-oc-live", daemon=True)
        _OC["ticker"] = t
        t.start()


def oc_shutdown():
    """Server shutdown hook (runs before journal_cleanup_temporary): stop a scan, then undo the offsets unless
    keep-until-reboot is on."""
    _OC["shutdown"] = True              # stays True: a scan finally that runs late still restores stock
    try:
        _oc_stop_scan(10.0)
        _oc_revert_all((OC_SRC_SCAN,))
        oc_sync_keep()
        if not oc_keep_until_reboot():
            _oc_revert_all((OC_SRC_APPLY,))
        else:
            log("oc: keep until reboot is on; offsets left applied")
    except Exception:
        log_exc("oc shutdown")
    finally:
        try:
            dev = _OC.get("dev")
            if dev is not None and not oc_entries((OC_SRC_APPLY,)):
                dev.close()
        except Exception:
            pass


def oc_recover():
    """Start-up (after journal_recover / journal_cleanup_temporary): offsets of an earlier session are reverted unless
    keep-until-reboot is on AND the PC has not rebooted since; offsets a reboot already cleared are just closed."""
    out = []
    keep = oc_keep_until_reboot()
    boot = oc_boot_epoch()
    for e in reversed(oc_entries()):    # newest first, so each "before" is put back in the right order
        op = e.get("op") or {}
        try:
            same_boot = bool(boot and op.get("boot") and abs(float(op["boot"]) - boot) < OC_BOOT_TOLERANCE_S)
        except (TypeError, ValueError):
            same_boot = False
        if keep and same_boot and e.get("source") == OC_SRC_APPLY:
            out.append((e["id"], "kept"))
            continue
        ok, cur = _jr_read_raw(OC_KIND, op, OC_KIND)
        if ok and cur == (e.get("before") or {"core_mhz": 0, "mem_mhz": 0}):
            _oc_close_entry(e["id"], "session_ended")
            out.append((e["id"], "closed"))
        else:
            r = journal_revert_entry(e["id"], force=True)
            out.append((e["id"], r.get("result")))
    if out:
        log("oc recovery: %s" % out, level="warn")
    try:
        c, m = oc_dev().get_offsets()
        oc_state_write(c, m, "startup")
    except Exception:
        pass
    return out


# lifetime hooks and admin-only routes (80_server loads before this module)
if oc_shutdown not in SRV_SHUTDOWN_HOOKS:
    SRV_SHUTDOWN_HOOKS.append(oc_shutdown)
if "oc_recover" not in SRV_STARTUP_NAMES:
    SRV_STARTUP_NAMES = tuple(SRV_STARTUP_NAMES) + ("oc_recover",)
if "/api/oc/" not in SRV_ADMIN_PREFIXES:
    SRV_ADMIN_PREFIXES.append("/api/oc/")


# ---------------------------------------------------------------------------
# Offset state file (volt_data/oc_state.json) for the overlay runtime's session meta.
# Why a file and not NVML in the runtime: the runtime stays a tiny process that never calls the offset functions
# (method probing, the memory unit factor and the VF fallback live only here), and every VOLT write already goes
# through _oc_journal_write. The file carries the boot time; the runtime treats a file from an earlier boot as stock
# (a reboot clears the driver offsets). Offsets set by another tool are written too when VOLT's status sees them.
# ---------------------------------------------------------------------------

_OC_STATE_LAST = {"v": None}


def oc_state_write(core, mem, why):
    v = (int(core), int(mem))
    try:
        write_json(OC_STATE_FILE, {"core_mhz": v[0], "mem_mhz": v[1], "boot": oc_boot_epoch(), "at": round(time.time(), 3),
                                   "why": why, "scan": bool(_OC.get("scan") and _OC["scan"].get("running"))})
        _OC_STATE_LAST["v"] = v
    except Exception:
        log_exc("oc: state file")


def oc_state_sync(current):
    """Status / startup read the real offsets: keep the state file in line (cheap: only writes on change)."""
    try:
        c, m = current.get("core_mhz"), current.get("mem_mhz")
        if c is None or m is None:
            return
        if _OC_STATE_LAST["v"] != (int(c), int(m)) or not os.path.exists(OC_STATE_FILE):
            oc_state_write(c, m, "read")
    except Exception:
        log_exc("oc: state sync")


def oc_state_read():
    d = read_json(OC_STATE_FILE, None)
    return d if isinstance(d, dict) else None


# ---------------------------------------------------------------------------
# Safety zones ("curva de segurança"): typical bands for an RTX 4060 Laptop until a scan has run on THIS GPU, then
# anchored to the scan: green up to the saved result, yellow up to the last stable rung, red from the failed rung (or
# above the last tested one) to VOLT's hard maximum. Below stock is always green.
# ---------------------------------------------------------------------------

OC_ZONES_DEFAULT = {"core": (75, 120), "mem": (250, 400)}     # green up to a, yellow a..b, red b..max (displayed MHz)


def _oc_band(lo, hi, level, why):
    return {"from": int(lo), "to": int(hi), "level": level, "why": why}


def oc_zones(lim=None, scans=None):
    lim = lim or dict(OC_LIMITS)
    if scans is None:
        scans = read_json(OC_SCAN_FILE, {}) or {}
    out = {"basis_axis": {}, "scan_when": None, "ladder": {}}
    whens = []
    for axis in ("core", "mem"):
        lo, hi = lim[axis + "_min"], lim[axis + "_max"]
        step = lim["step_core"] if axis == "core" else lim["step_mem"]
        bands = []
        if lo < 0:
            bands.append(_oc_band(lo, 0, "green", L(
                "Below stock: lower clocks, a little less heat. Nothing to lose but FPS.",
                "Abaixo do original: clock menor, um pouco menos de calor. Só perde FPS.")))
        sc = scans.get(axis) if isinstance(scans.get(axis), dict) else None
        res = (sc or {}).get("result") if sc else None
        steps = [x for x in ((sc or {}).get("steps") or []) if isinstance(x, dict)]
        if res and res.get("last_stable") is not None and (sc or {}).get("target", axis) == axis:
            safe = int(clamp(int(res.get(axis + "_mhz") or 0), 0, hi))
            last = int(clamp(int(res.get("last_stable") or 0), 0, hi))
            failed = res.get("failed_at")
            red_from = int(clamp(int(failed), 0, hi)) if failed is not None else last
            reason = None
            for x in steps:
                if x.get("ok") is False:
                    reason = x.get("reason")
                    break
            rtxt = OC_REASONS.get(reason) if reason else None
            if safe > 0:
                bands.append(_oc_band(0, safe, "green", L(
                    "Up to the scan result (+%d MHz): passed the stability test on this GPU, with a 2-step margin." % safe,
                    "Até o resultado da busca (+%d MHz): passou no teste de estabilidade nesta GPU, com margem de 2 passos." % safe)))
            if red_from > safe:
                bands.append(_oc_band(safe, red_from, "yellow", L(
                    "Between the result and the last stable rung (+%d MHz): it passed, but with no margin. A game can "
                    "still crash where a short test did not." % last,
                    "Entre o resultado e o último degrau estável (+%d MHz): passou, mas sem margem. Um jogo ainda pode "
                    "travar onde um teste curto não travou." % last)))
            if hi > red_from:
                if failed is not None:
                    why = L("From +%d MHz the scan failed on this GPU%s." % (red_from, (": " + rtxt["en"].rstrip(".")) if rtxt else ""),
                            "A partir de +%d MHz a busca falhou nesta GPU%s." % (red_from, (": " + rtxt["pt"].rstrip(".")) if rtxt else ""))
                else:
                    why = L("Above +%d MHz was not tested (the scan stopped there)." % red_from,
                            "Acima de +%d MHz não foi testado (a busca parou ali)." % red_from)
                bands.append(_oc_band(red_from, hi, "red", why))
            out["basis_axis"][axis] = "scan"
            if sc.get("ended"):
                whens.append(sc["ended"])
            out["ladder"][axis] = [{"offset": x.get("offset"), "ok": x.get("ok"), "temp_c": x.get("temp_c"),
                                    "clock_mhz": x.get("clock_mhz"), "reason": x.get("reason")} for x in steps]
        else:
            a, b = OC_ZONES_DEFAULT[axis]
            a, b = min(a, hi), min(b, hi)
            if a > 0:
                bands.append(_oc_band(0, a, "green", L(
                    "Typical for an RTX 4060 Laptop and usually stable. Not tested on your PC yet.",
                    "Faixa típica da RTX 4060 Laptop, geralmente estável. Ainda não testada no seu PC.")))
            if b > a:
                bands.append(_oc_band(a, b, "yellow", L(
                    "Works on many cards and fails on others. Run the automatic search before using it every day.",
                    "Funciona em muitas placas e falha em outras. Rode a busca automática antes de usar no dia a dia.")))
            if hi > b:
                bands.append(_oc_band(b, hi, "red", L(
                    "Near VOLT's ceiling: driver resets%s become likely." % (" and artifacts" if axis == "mem" else ""),
                    "Perto do teto do VOLT: travamentos do driver%s ficam prováveis." % (" e artefatos" if axis == "mem" else ""))))
            out["basis_axis"][axis] = "default"
            if steps:     # a scan that gave no result (baseline failed / error) still shows its points
                out["ladder"][axis] = [{"offset": x.get("offset"), "ok": x.get("ok"), "temp_c": x.get("temp_c"),
                                        "clock_mhz": x.get("clock_mhz"), "reason": x.get("reason")} for x in steps]
        out[axis] = bands
        out["step_" + axis] = step
    out["basis"] = "scan" if "scan" in out["basis_axis"].values() else "default"
    out["scan_when"] = max(whens) if whens else None
    return out


def oc_zone_of(zones, axis, v):
    """Level of an offset: the band that holds it (a boundary belongs to the safer band)."""
    order = {"green": 0, "yellow": 1, "red": 2}
    best = None
    for b in zones.get(axis) or []:
        if b["from"] <= v <= b["to"]:
            if best is None or order[b["level"]] < order[best]:
                best = b["level"]
    return best or ("red" if v > 0 else "green")


# ---------------------------------------------------------------------------
# Estimate. A small, honest model the UI evaluates live (same formula in 20_oc.js, ocEstimate):
#   share not limited = 1 - power-limited - thermal-limited (from recorded sessions, else a laptop assumption);
#   clock gain = core x (free x 0.85..1.0 + limited x 0.2..0.55)   (under a power cap the V/F shift still buys a little);
#   FPS from core = clock% x GPU-bound share x 0.55..0.9;  FPS from memory = mem% x GPU-bound share x 0.05..0.3;
#   power = free x W x clock% x 0.6..1.2 (+0..1 W when capped, the same watts) + memory 0.5..2.5 W per +500 MHz;
#   temperature = power change x 0.2..0.35 C/W. Everything is a range and labelled estimated.
# ---------------------------------------------------------------------------

OC_EST_GENERIC = {"power_limited": 0.7, "thermal_limited": 0.05, "gpu_bound": 0.75, "base_clock": 2400.0,
                  "mem_clock": 8001.0, "power_w": 85.0, "temp_c": 74.0}
OC_EST_COEF = {"free_lo": 0.85, "free_hi": 1.0, "lim_lo": 0.2, "lim_hi": 0.55, "neg_lo": 0.9, "neg_hi": 1.0,
               "fps_lo": 0.55, "fps_hi": 0.9, "mem_lo": 0.05, "mem_hi": 0.3, "pw_lo": 0.6, "pw_hi": 1.2,
               "cap_w_hi": 1.0, "mem_w_lo": 0.5, "mem_w_hi": 2.5, "c_per_w_lo": 0.2, "c_per_w_hi": 0.35}
OC_EST_MIN_S = 120
_OC_MODEL_CACHE = {"key": None, "t": 0.0, "val": None}


def _oc_wavg(rows, k):
    num = den = 0.0
    for r in rows:
        v = r.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            w = float(r.get("seconds") or 0)
            num += v * w
            den += w
    return (num / den) if den else None


def _oc_model_from(rows):
    pl = _oc_wavg(rows, "power_cap_pct")
    th = _oc_wavg(rows, "thermal_pct")
    gb = _oc_wavg(rows, "gpu_bound_pct")
    g = OC_EST_GENERIC
    m = {"power_limited": round(pl / 100.0, 3) if pl is not None else g["power_limited"],
         "thermal_limited": round(th / 100.0, 3) if th is not None else g["thermal_limited"],
         "gpu_bound": round(gb / 100.0, 3) if gb is not None else g["gpu_bound"],
         "base_clock": round(_oc_wavg(rows, "gpu_clock_avg") or g["base_clock"]),
         "mem_clock": g["mem_clock"],
         "power_w": round(_oc_wavg(rows, "gpu_power_avg") or g["power_w"], 1),
         "temp_c": round(_oc_wavg(rows, "gpu_temp_avg") or g["temp_c"], 1),
         "n": len(rows), "minutes": int(round(sum(float(r.get("seconds") or 0) for r in rows) / 60.0)),
         "measured": {"power_limited": pl is not None, "gpu_bound": gb is not None}}
    m["confidence"] = "medium" if (m["n"] >= 2 and m["minutes"] >= 30 and pl is not None and gb is not None) else "low"
    return m


def oc_estimate_model(rows=None):
    """Model inputs from recorded sessions (stock ones first), overall and per game. Cached for 20 s."""
    if rows is None:
        try:
            rows = sessions_list() if "sessions_list" in globals() else []
        except Exception:
            log_exc("oc: sessions for the estimate")
            rows = []
        key = json.dumps([(r.get("id"), r.get("seconds")) for r in rows])
        if _OC_MODEL_CACHE["key"] == key and time.time() - _OC_MODEL_CACHE["t"] < 20 and _OC_MODEL_CACHE["val"]:
            return copy.deepcopy(_OC_MODEL_CACHE["val"])
    else:
        key = None
    use = [r for r in rows if (r.get("seconds") or 0) >= OC_EST_MIN_S and r.get("gpu_util_avg") is not None
           and not r.get("active")]
    stock = [r for r in use if (r.get("oc") or {}).get("state") == "stock"]
    base = (stock if stock else [r for r in use if (r.get("oc") or {}).get("state") != "mixed"])[:12]
    if base:
        model = _oc_model_from(base)
        model["basis"] = "sessions"
    else:
        model = dict(OC_EST_GENERIC)
        model.update({"n": 0, "minutes": 0, "basis": "generic", "confidence": "low",
                      "measured": {"power_limited": False, "gpu_bound": False}})
    games = collections.OrderedDict()
    for r in base:
        games.setdefault(r.get("game") or "?", []).append(r)
    model["games"] = []
    for gname, grs in sorted(games.items(), key=lambda kv: -sum(float(r.get("seconds") or 0) for r in kv[1]))[:5]:
        gm = _oc_model_from(grs)
        gm["game"] = gname
        model["games"].append(gm)
    model["coef"] = dict(OC_EST_COEF)
    if key is not None:
        _OC_MODEL_CACHE.update({"key": key, "t": time.time(), "val": copy.deepcopy(model)})
    return model


def _oc_pair(a, b, nd=1):
    lo, hi = (a, b) if a <= b else (b, a)
    return [round(lo, nd), round(hi, nd)]


def oc_estimate(core, mem, model=None, game=None):
    """Expected change vs stock for offsets (core, mem). Ranges; see the model notes above."""
    model = model or oc_estimate_model()
    m = model
    if game:
        for gm in model.get("games") or []:
            if gm.get("game") == game:
                m = gm
                break
    C = model.get("coef") or OC_EST_COEF
    core, mem = float(core or 0), float(mem or 0)
    pl = clamp(float(m.get("power_limited") or 0), 0.0, 1.0)
    th = clamp(float(m.get("thermal_limited") or 0), 0.0, 1.0 - pl)
    gb = clamp(float(m.get("gpu_bound") or 0), 0.0, 1.0)
    free = 1.0 - pl - th
    lim_share = pl + th
    base = float(m.get("base_clock") or OC_EST_GENERIC["base_clock"])
    mclk = float(m.get("mem_clock") or OC_EST_GENERIC["mem_clock"])
    pw = float(m.get("power_w") or OC_EST_GENERIC["power_w"])
    if core >= 0:
        k_lo, k_hi = free * C["free_lo"] + lim_share * C["lim_lo"], free * C["free_hi"] + lim_share * C["lim_hi"]
    else:
        k_lo, k_hi = C["neg_lo"], C["neg_hi"]
    clk = _oc_pair(core * k_lo, core * k_hi, 0)
    clk_pct = [100.0 * clk[0] / base, 100.0 * clk[1] / base]
    mem_pct = 100.0 * mem / mclk
    f_core = _oc_pair(clk_pct[0] * gb * C["fps_lo"], clk_pct[1] * gb * C["fps_hi"], 3)
    f_mem = _oc_pair(mem_pct * gb * C["mem_lo"], mem_pct * gb * C["mem_hi"], 3)
    fps = [round(f_core[0] + f_mem[0], 1), round(f_core[1] + f_mem[1], 1)]
    cap_w = (C["cap_w_hi"] * lim_share) if core > 0 else 0.0
    w_lo = free * pw * clk_pct[0] / 100.0 * C["pw_lo"] + mem / 500.0 * C["mem_w_lo"]
    w_hi = free * pw * clk_pct[1] / 100.0 * C["pw_hi"] + cap_w + mem / 500.0 * C["mem_w_hi"]
    watts = _oc_pair(w_lo, w_hi, 1)
    temp = _oc_pair(watts[0] * (C["c_per_w_lo"] if watts[0] >= 0 else C["c_per_w_hi"]),
                    watts[1] * (C["c_per_w_hi"] if watts[1] >= 0 else C["c_per_w_lo"]), 1)
    pct = lambda v: int(round(100 * v))
    if model.get("basis") == "sessions":
        basis = L("Based on your sessions%s (%d, %d min): power-limited %d%% of the time, GPU-bound %d%%."
                  % ((" of " + game) if m is not model else "", m.get("n") or 0, m.get("minutes") or 0, pct(pl), pct(gb)),
                  "Baseado nas suas sessões%s (%d, %d min): limitada por energia %d%% do tempo, GPU no limite %d%%."
                  % ((" de " + game) if m is not model else "", m.get("n") or 0, m.get("minutes") or 0, pct(pl), pct(gb)))
    else:
        basis = L("No recorded sessions yet: typical laptop assumption (power-limited about %d%% of the time)." % pct(pl),
                  "Sem sessões gravadas ainda: suposição típica de notebook (limitada por energia ~%d%% do tempo)." % pct(pl))
    return {"core_mhz": int(core), "mem_mhz": int(mem), "fps_pct": fps, "clock_mhz": clk,
            "clock_pct": [round(clk_pct[0], 1), round(clk_pct[1], 1)], "power_w": watts, "temp_c": temp,
            "confidence": m.get("confidence") or "low", "basis": basis, "estimated": True,
            "inputs": {"power_limited": pl, "thermal_limited": th, "gpu_bound": gb, "base_clock": base,
                       "power_w": pw, "game": game if m is not model else None}}


def oc_measured():
    try:
        return sessions_oc_measured() if "sessions_oc_measured" in globals() else {"games": [], "best": None}
    except Exception:
        log_exc("oc: measured")
        return {"games": [], "best": None}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@route("GET", "/api/oc/status")
def api_oc_status(req):
    return oc_status()


@route("GET", "/api/oc/live")
def api_oc_live(req):
    """Cheap live sample; also keeps the 1 s SSE 'oc' ticker alive for OC_LIVE_IDLE_S."""
    oc_touch()
    dev = oc_dev()
    try:
        cur = dev.get_offsets()
        current = {"core_mhz": cur[0], "mem_mhz": cur[1]}
    except Exception:
        current = None
    return {"live": _oc_live(dev), "current": current, "scan": oc_scan_last()}


@route("GET", "/api/oc/estimate")
def api_oc_estimate(req):
    q = req.query or {}
    core = oc_parse_offset(q.get("core", "0") or "0", "core")
    mem = oc_parse_offset(q.get("mem", "0") or "0", "mem")
    lim = oc_effective_limits((oc_dev().probe() or {}).get("range"))
    core, mem = oc_clamp_offsets(core, mem, lim)
    zones = oc_zones(lim)
    out = oc_estimate(core, mem, game=q.get("game") or None)
    out["zones"] = {"core": oc_zone_of(zones, "core", core), "mem": oc_zone_of(zones, "mem", mem)}
    return out


@route("POST", "/api/oc/apply")
def api_oc_apply(req):
    body = req.body or {}
    oc_require_confirm(body)
    if _oc_scan_running():
        raise ApiError(409, L("A stability scan is running. Wait for it or cancel it.",
                              "Uma varredura está rodando. Espere ou cancele."))
    dev = oc_dev()
    p = dev.probe() or {}
    try:
        cur = dev.get_offsets()
    except Exception:
        cur = (0, 0)
    core = oc_parse_offset(body["core_mhz"], "core_mhz") if body.get("core_mhz") is not None else int(cur[0])
    mem = oc_parse_offset(body["mem_mhz"], "mem_mhz") if body.get("mem_mhz") is not None else int(cur[1])
    oc_check_limits(core, mem, oc_effective_limits(p.get("range")))
    if (core and not p.get("core")) or (mem and not p.get("mem")):
        raise ApiError(409, p.get("reason") or L("Not supported on this GPU.", "Sem suporte nesta GPU."),
                       "not_supported")
    if mem and mem != int(cur[1]) and not oc_mem_unit_ok(dev):
        raise ApiError(409, oc_mem_unit_reason(), "mem_unit_unverified")
    zones = oc_zones(oc_effective_limits(p.get("range")))
    red = [a for a, v in (("core", core), ("mem", mem)) if oc_zone_of(zones, a, v) == "red"]
    if red and body.get("ack_red") is not True:
        raise ApiError(409, L("This target is in the red zone (%s). Confirm the red-zone risk explicitly first."
                              % ", ".join(red),
                              "Este alvo está na zona vermelha (%s). Confirme o risco da zona vermelha antes."
                              % ", ".join("núcleo" if a == "core" else "memória" for a in red)), "red_zone_ack")
    if core > 0 or mem > 0:
        t = (_oc_live(dev) or {}).get("temp_c")
        if t is not None and t > OC_TEMP_ABORT_C:
            raise ApiError(409, L("GPU at %d C: let it cool below %d C first." % (t, OC_TEMP_ABORT_C),
                                  "GPU a %d C: deixe esfriar abaixo de %d C antes." % (t, OC_TEMP_ABORT_C)))
    res = oc_apply(core, mem)
    return {"ok": bool(res.get("ok")), "result": res, "status": oc_status()}


@route("POST", "/api/oc/reset")
def api_oc_reset(req):
    # a running scan puts stock back itself (journaled) before anything else is undone; see oc_scan_engine's finally
    stopped = _oc_stop_scan()
    with _OC_LOCK:
        res = _oc_revert_all()
    try:
        _jr_after_change()
    except Exception:
        pass
    ok = stopped and all(r.get("result") in ("reverted", "already", "skipped") for r in res)
    return {"ok": ok, "results": res, "scan_stopped": stopped, "status": oc_status()}


@route("POST", "/api/oc/scan")
def api_oc_scan(req):
    body = req.body or {}
    if body.get("action") == "cancel":
        sc = _OC.get("scan")
        if sc and sc.get("running") and sc.get("job_id"):
            job_cancel(sc["job_id"])
        return {"ok": True, "scan": _oc_scan_public(sc)}
    oc_require_confirm(body)
    target = body.get("target")
    if target not in ("core", "mem"):
        raise ApiError(400, L("target must be core or mem", "target precisa ser core ou mem"))
    lo, hi, dflt = OC_SCAN_SECONDS
    secs = body.get("seconds_per_step", dflt)
    secs = dflt if isinstance(secs, bool) else safe_int(secs, dflt)
    secs = int(clamp(secs, lo, hi))
    p = oc_dev().probe() or {}
    if not p.get(target):
        raise ApiError(409, p.get("reason") or L("Not supported on this GPU.", "Sem suporte nesta GPU."),
                       "not_supported")
    with _OC_LOCK:
        if _oc_scan_running():
            raise ApiError(409, L("A scan is already running.", "Já há uma varredura rodando."))
        title = L("GPU stability scan (%s)" % target,
                  "Varredura de estabilidade da GPU (%s)" % ("núcleo" if target == "core" else "memória"))
        job = job_submit("oc_scan", title, oc_scan_job, target, secs)
        _OC["scan"] = {"running": True, "job_id": job["id"], "target": target, "seconds_per_step": secs, "steps": [],
                       "result": None, "outcome": None, "reason": None, "started": now_iso(), "ended": None,
                       "step_now": None, "plan": None, "pre": None, "mem_unit_check": None}
    oc_touch()
    return {"ok": True, "job": job, "scan": _oc_scan_public(_OC["scan"])}


@route("POST", "/api/oc/profile")
def api_oc_profile(req):
    body = req.body or {}
    action = body.get("action")
    if action == "clear":
        try:
            os.remove(OC_PROFILE_FILE)
        except OSError:
            pass
        return {"ok": True, "profile": None}
    if action != "save":
        raise ApiError(400, L("action must be save or clear", "action precisa ser save ou clear"))
    try:
        core, mem = oc_dev().get_offsets()
    except Exception:
        raise ApiError(409, L("Could not read the current offsets.", "Não consegui ler os offsets atuais."))
    verified = None
    data = read_json(OC_SCAN_FILE, {}) or {}
    for tgt in ("core", "mem"):
        sc = data.get(tgt) or {}
        r = sc.get("result") or {}
        if r and (core or mem) and r.get(tgt + "_mhz") == (core if tgt == "core" else mem):
            ended = sc.get("ended") or ""
            verified = ended if ended > (verified or "") else verified
    prof = {"core_mhz": int(core), "mem_mhz": int(mem), "saved": now_iso(), "verified_at": verified}
    write_json(OC_PROFILE_FILE, prof)
    return {"ok": True, "profile": prof}


@route("POST", "/api/oc/keep")
def api_oc_keep(req):
    body = req.body or {}
    settings_set("oc_keep_until_reboot", bool(body.get("on")))
    oc_sync_keep()
    return {"ok": True, "keep_until_reboot": oc_keep_until_reboot()}
