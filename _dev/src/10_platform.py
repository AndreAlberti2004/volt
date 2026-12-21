# ===========================================================================
# MODULE 10_platform.py
# ===========================================================================
# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# 10_platform: subprocess + PowerShell, registry, power (powrprof API), services (SCM API), nvidia-smi,
# displays (CCD API), timer resolution, mouse, processes, OS / hardware / anti-cheat detection.
#
# Rules kept here:
#  - System tools always run by absolute System32 path (CreateProcess searches python.exe's folder first).
#  - Output decoded UTF-8 first, then the OEM / ANSI code pages (powercfg, reg, sc write OEM bytes when piped).
#  - Locale-free sources only (APIs, registry, ConvertTo-Json); never parse localized text.
#  - Reads: DEMO or non-Windows -> demo profile of his laptop (+ simulation overlay).
#           Windows --dry-run -> REAL reads with the simulation overlay on top.
#  - Writes: DRY_RUN -> simulation overlay in DATA_DIR/sim_state.json, never the system.
#            Real writes are always read back; success is never assumed from a return code.
#  - Fixed-width ctypes types (W_*), so struct layouts are checkable on Linux.
# ---------------------------------------------------------------------------

_PL_FAKE = bool(DEMO or not IS_WIN)

# ---- fixed-width Windows types (ctypes.wintypes.DWORD is 8 bytes on LP64 Linux) ----
W_BYTE = ctypes.c_ubyte
W_WORD = ctypes.c_uint16
W_DWORD = ctypes.c_uint32
W_LONG = ctypes.c_int32
W_BOOL = ctypes.c_int32
W_WCHAR = ctypes.c_uint16
W_QWORD = ctypes.c_uint64
W_SIZE = ctypes.c_size_t
W_HANDLE = ctypes.c_void_p


class W_GUID(ctypes.Structure):
    _fields_ = [("Data1", W_DWORD), ("Data2", W_WORD), ("Data3", W_WORD), ("Data4", W_BYTE * 8)]


def w_guid(s):
    """'381b4222-...' -> W_GUID."""
    g = W_GUID()
    ctypes.memmove(ctypes.byref(g), uuid.UUID(str(s)).bytes_le, 16)
    return g


def w_guid_str(g):
    return str(uuid.UUID(bytes_le=ctypes.string_at(ctypes.addressof(g), 16)))


def w_str(arr):
    """Fixed WCHAR (uint16) array -> str, stops at the first NUL. Handles surrogate pairs."""
    try:
        raw = ctypes.string_at(ctypes.addressof(arr), ctypes.sizeof(arr))
        return raw.decode("utf-16-le", "replace").split("\x00", 1)[0]
    except Exception:
        return "".join(chr(c) for c in arr).split("\x00", 1)[0]


_PL_DLLS = {}


def _pl_dll(name):
    d = _PL_DLLS.get(name)
    if d is None:
        d = ctypes.WinDLL(name, use_last_error=True)
        _PL_DLLS[name] = d
    return d


def _pl_fn(dll, name, restype, argtypes):
    f = getattr(_pl_dll(dll), name)
    f.restype = restype
    f.argtypes = argtypes
    return f


def _pl_lasterr():
    try:
        return ctypes.get_last_error()
    except Exception:
        return 0


def _pl_close(h):
    try:
        if h:
            _pl_fn("kernel32", "CloseHandle", W_BOOL, [W_HANDLE])(h)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Simulation overlay (DRY_RUN writes land here; persisted in DATA_DIR so demo state survives a restart)
# ---------------------------------------------------------------------------

_PL_SIM_FILE = os.path.join(DATA_DIR, "sim_state.json")
_PL_SIM_LOCK = threading.RLock()
_PL_SIM = {"data": None}


def _pl_sim_data():
    if _PL_SIM["data"] is None:
        d = read_json(_PL_SIM_FILE, {})
        _PL_SIM["data"] = d if isinstance(d, dict) else {}
    return _PL_SIM["data"]


def plat_sim_get(key, default=None):
    with _PL_SIM_LOCK:
        v = _pl_sim_data().get(key)
        return copy.deepcopy(v) if v is not None else default


def plat_sim_set(key, value):
    with _PL_SIM_LOCK:
        _pl_sim_data()[key] = value
        try:
            write_json(_PL_SIM_FILE, _pl_sim_data())
        except Exception:
            log_exc("sim_state write")


def plat_sim_del(key):
    with _PL_SIM_LOCK:
        if key in _pl_sim_data():
            del _pl_sim_data()[key]
            try:
                write_json(_PL_SIM_FILE, _pl_sim_data())
            except Exception:
                log_exc("sim_state write")


def plat_sim_items(prefix):
    with _PL_SIM_LOCK:
        return [(k, copy.deepcopy(v)) for k, v in _pl_sim_data().items() if k.startswith(prefix)]


def plat_sim_reset():
    with _PL_SIM_LOCK:
        _PL_SIM["data"] = {}
        try:
            write_json(_PL_SIM_FILE, {})
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

def is_admin():
    if DEMO:
        return True  # demo pretends to be elevated, like the real app always is
    if not IS_WIN:
        try:
            return os.geteuid() == 0
        except Exception:
            return False
    try:
        return bool(_pl_fn("shell32", "IsUserAnAdmin", W_BOOL, [])())
    except Exception:
        return False


ADMIN = is_admin()


# ---------------------------------------------------------------------------
# Processes: absolute System32 paths, decoding, run()
# ---------------------------------------------------------------------------

_PL_SYSDIR = [None]
_PL_SYS_TOOLS = {"powershell": "WindowsPowerShell\\v1.0\\powershell.exe"}
_PL_KNOWN_TOOLS = {"powershell", "powercfg", "reg", "sc", "netsh", "bcdedit", "fsutil", "schtasks", "taskkill",
                   "tasklist", "wevtutil", "pnputil", "dism", "vssadmin", "ipconfig", "ping", "w32tm", "chcp",
                   "manage-bde", "cmd", "route", "driverquery", "systeminfo", "compact", "cleanmgr", "certutil",
                   "wsl", "shutdown", "explorer", "rundll32", "control", "mmc", "msinfo32", "perfmon", "typeperf",
                   "logman", "wpr", "sfc", "defrag", "chkdsk", "icacls", "takeown", "where"}


def _pl_system32():
    if _PL_SYSDIR[0]:
        return _PL_SYSDIR[0]
    path = None
    if IS_WIN:
        try:
            buf = ctypes.create_unicode_buffer(520)
            n = _pl_fn("kernel32", "GetSystemDirectoryW", W_DWORD, [ctypes.c_wchar_p, W_DWORD])(buf, 520)
            if 0 < n < 520:
                path = buf.value
        except Exception:
            path = None
        # 32-bit Python on 64-bit Windows: System32 is redirected to SysWOW64, Sysnative reaches the real one
        if path and struct.calcsize("P") == 4:
            native = os.path.join(os.path.dirname(path), "Sysnative")
            if os.path.isdir(native):
                path = native
    if not path:
        path = (os.environ.get("SystemRoot") or "C:\\Windows").rstrip("\\/") + "\\System32"
    _PL_SYSDIR[0] = path
    return path


def sys_exe(name):
    """Absolute path of a Windows system tool: sys_exe('powercfg') -> C:\\WINDOWS\\system32\\powercfg.exe.
    explorer.exe lives in the Windows folder, not System32."""
    n = str(name).strip()
    if not n or re.search(r"[\\/:\"<>|*?]", n):
        raise ValueError("sys_exe expects a bare tool name, got %r" % name)
    low = n.lower()
    if low.endswith(".exe"):
        low = low[:-4]
    if low == "explorer":
        return os.path.dirname(_pl_system32().rstrip("\\/")) + "\\explorer.exe"
    return _pl_system32() + "\\" + _PL_SYS_TOOLS.get(low, low + ".exe")


_PL_CP = {"list": None}


def _pl_codepages():
    if _PL_CP["list"] is None:
        cps = []
        if IS_WIN:
            for fn in ("GetOEMCP", "GetACP"):
                try:
                    cp = int(_pl_fn("kernel32", fn, W_DWORD, [])())
                    if cp and cp not in cps:
                        cps.append(cp)
                except Exception:
                    pass
        _PL_CP["list"] = cps
    return _PL_CP["list"]


def plat_decode(b, codepages=None):
    """bytes -> str: UTF-8 strict first, then the OEM and ANSI code pages (or the ones given), then latin-1."""
    if not b:
        return ""
    if isinstance(b, str):
        return b
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for cp in (_pl_codepages() if codepages is None else codepages):
        try:
            return b.decode("cp%d" % int(cp))
        except (UnicodeDecodeError, LookupError, ValueError):
            pass
    return b.decode("latin-1", "replace")


def _pl_kill_tree(p):
    if IS_WIN:
        try:
            subprocess.run([sys_exe("taskkill"), "/T", "/F", "/PID", str(p.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
                           timeout=10)
        except Exception:
            pass
    try:
        p.kill()
    except Exception:
        pass


def run(cmd_list, timeout=20, input_text=None, env=None, quiet=False):
    """Run a command list (never a shell string). Returns (rc, stdout, stderr) as text.
    rc -1 = could not start, -2 = timeout (the whole process tree is killed). Bare system tool names
    (powercfg, reg, sc, ...) are replaced by their absolute System32 path on Windows."""
    cmd = [str(c) for c in (cmd_list or [])]
    if not cmd:
        return -1, "", "empty command"
    head = cmd[0]
    if IS_WIN and not re.search(r"[\\/]", head) and re.sub(r"(?i)\.exe$", "", head).lower() in _PL_KNOWN_TOOLS:
        cmd[0] = sys_exe(head)
    data = None
    if input_text is not None:
        data = input_text.encode("utf-8") if isinstance(input_text, str) else bytes(input_text)
    t0 = time.time()
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                             creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
    except (OSError, ValueError) as e:
        if not quiet:
            log("run: could not start %s: %s" % (os.path.basename(cmd[0]), e), level="debug")
        return -1, "", str(e)
    try:
        out, err = p.communicate(input=data, timeout=timeout)
    except subprocess.TimeoutExpired:
        _pl_kill_tree(p)
        try:
            out, err = p.communicate(timeout=5)
        except Exception:
            out, err = b"", b""
        log("run: timeout after %ss: %s" % (timeout, os.path.basename(cmd[0])), level="warn")
        return -2, plat_decode(out), "timeout after %ss" % timeout
    except Exception as e:
        _pl_kill_tree(p)
        return -1, "", str(e)
    if not quiet:
        log("run %s rc=%s %dms" % (os.path.basename(cmd[0]), p.returncode, int((time.time() - t0) * 1000)),
            level="debug")
    return p.returncode, plat_decode(out), plat_decode(err)


# ---------------------------------------------------------------------------
# PowerShell (Windows PowerShell 5.1, -EncodedCommand, UTF-8 output, data via env VOLT_ARG_*)
# ---------------------------------------------------------------------------

PS_PRELUDE = ("$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Continue';"
              "try{[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding $false}catch{};"
              "$OutputEncoding=New-Object System.Text.UTF8Encoding $false;")


def ps_quote(s):
    """PowerShell single-quoted literal. PowerShell also treats the curly quotes U+2018..U+201B as single quotes,
    so those are doubled too. Prefer passing data through env (ps_run(..., env={...})) over splicing."""
    t = str(s).replace("\x00", "")
    for q in ("'", "\u2018", "\u2019", "\u201a", "\u201b"):
        t = t.replace(q, q + q)
    return "'" + t + "'"


def ps_run(script, timeout=60, env=None, quiet=False):
    """Run a PowerShell script. env={'NAME': value} becomes $env:VOLT_ARG_NAME (non-strings as JSON).
    ErrorActionPreference is Continue: wrap optional sections in try{}catch{} yourself.
    Returns (rc, out, err); on non-Windows (-1, '', reason)."""
    if not IS_WIN:
        return -1, "", "PowerShell is only available on Windows"
    full = PS_PRELUDE + "\n" + str(script)
    child_env = None
    if env:
        child_env = dict(os.environ)
        for k, v in env.items():
            key = str(k)
            if not key.upper().startswith("VOLT_ARG_"):
                key = "VOLT_ARG_" + key
            val = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
            child_env[key] = val.replace("\x00", "")
    base = [sys_exe("powershell"), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
    enc = base64.b64encode(full.encode("utf-16-le")).decode("ascii")
    if len(enc) < 30000:
        return run(base + ["-EncodedCommand", enc], timeout=timeout, env=child_env, quiet=quiet)
    path = os.path.join(PATHS["cache"], "ps_%s.ps1" % uuid.uuid4().hex[:12])
    try:
        with open(path, "w", encoding="utf-8-sig") as f:  # BOM: PowerShell 5.1 reads BOM-less files as ANSI
            f.write(full)
        return run(base + ["-File", path], timeout=timeout, env=child_env, quiet=quiet)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def ps_parse_json(text):
    """Parse PowerShell output: strips a UTF-8 BOM and tolerates noise printed before or after the JSON."""
    if text is None:
        return None
    s = str(text).lstrip("\ufeff").strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except ValueError:
        pass
    dec = json.JSONDecoder()
    tries = 0
    for i, ch in enumerate(s):
        if ch in "{[":
            try:
                return dec.raw_decode(s, i)[0]
            except ValueError:
                tries += 1
                if tries > 8:
                    break
    return None


def ps_json(script, timeout=60, env=None):
    """Run a script that prints ONE JSON value (use ConvertTo-Json -Compress -Depth 4 -InputObject @(...) for a
    stable array shape). Returns the parsed object or None (and logs stderr)."""
    rc, out, err = ps_run(script, timeout=timeout, env=env)
    obj = ps_parse_json(out)
    if obj is None and (rc != 0 or (err or "").strip()) and IS_WIN:
        log("ps_json failed rc=%s: %s" % (rc, (err or out or "").strip()[:300]), level="warn")
    return obj


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

REG_NONE = 0
REG_SZ = 1
REG_EXPAND_SZ = 2
REG_BINARY = 3
REG_DWORD = 4
REG_MULTI_SZ = 7
REG_QWORD = 11
REG_TYPE_NAMES = {0: "REG_NONE", 1: "REG_SZ", 2: "REG_EXPAND_SZ", 3: "REG_BINARY", 4: "REG_DWORD",
                  7: "REG_MULTI_SZ", 11: "REG_QWORD"}
REG_HIVES = {"HKLM": "HKEY_LOCAL_MACHINE", "HKCU": "HKEY_CURRENT_USER", "HKCR": "HKEY_CLASSES_ROOT",
             "HKU": "HKEY_USERS", "HKCC": "HKEY_CURRENT_CONFIG"}
_PL_HIVE_LONG = dict((v, k) for k, v in REG_HIVES.items())


def _pl_hive(hive):
    if isinstance(hive, int) and winreg is not None:
        for short, longname in REG_HIVES.items():
            if getattr(winreg, longname, None) == hive:
                return short
    h = str(hive).strip().upper()
    if h in REG_HIVES:
        return h
    if h in _PL_HIVE_LONG:
        return _PL_HIVE_LONG[h]
    raise ValueError("unknown registry hive %r" % hive)


def _pl_hkey(short):
    return getattr(winreg, REG_HIVES[short])


def _pl_rpath(path):
    return str(path or "").replace("/", "\\").strip("\\")


def _pl_regkey(h, p, n):
    return "reg|%s|%s|%s" % (h, p.lower(), (n or "").lower())


def reg_jsonable(value):
    """Registry value -> JSON-safe (bytes become {'__bytes__': hex})."""
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": bytes(value).hex()}
    return value


def reg_from_jsonable(value):
    if isinstance(value, dict) and "__bytes__" in value:
        try:
            return bytes.fromhex(value["__bytes__"])
        except ValueError:
            return b""
    return value


def _pl_reg_coerce(value, rtype):
    t = int(rtype)
    if t == REG_DWORD:
        v = int(value)
        if -0x80000000 <= v < 0:
            v &= 0xFFFFFFFF
        if not 0 <= v <= 0xFFFFFFFF:
            raise ValueError("DWORD out of range")
        return v
    if t == REG_QWORD:
        v = int(value)
        if -0x8000000000000000 <= v < 0:
            v &= 0xFFFFFFFFFFFFFFFF
        if not 0 <= v <= 0xFFFFFFFFFFFFFFFF:
            raise ValueError("QWORD out of range")
        return v
    if t in (REG_SZ, REG_EXPAND_SZ):
        if value is None:
            raise TypeError("string value required")
        return str(value)
    if t == REG_MULTI_SZ:
        if isinstance(value, str):
            return [value]
        return [str(x) for x in value]
    if t in (REG_BINARY, REG_NONE):
        if value is None:
            return None if t == REG_NONE else b""
        if isinstance(value, dict):
            return reg_from_jsonable(value)
        if isinstance(value, str):
            return bytes.fromhex(value)
        return bytes(bytearray(value))
    raise ValueError("unsupported registry type %r" % rtype)


def _pl_reg_equal(a, b):
    if isinstance(a, (bytes, bytearray)) or isinstance(b, (bytes, bytearray)):
        return bytes(a or b"") == bytes(b or b"")
    return a == b


# Demo registry: a small slice of his laptop (values VOLT reads for its own logic). (hive, path lower) -> values
_PL_DEMO_REG_SRC = [
    ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", [
        ("ProductName", "Windows 10 Home", REG_SZ),  # sic: Windows 11 keeps "Windows 10" here
        ("CurrentBuildNumber", "26200", REG_SZ), ("CurrentBuild", "26200", REG_SZ), ("UBR", 6899, REG_DWORD),
        ("DisplayVersion", "25H2", REG_SZ), ("EditionID", "Core", REG_SZ)]),
    ("HKLM", r"HARDWARE\DESCRIPTION\System\BIOS", [
        ("SystemManufacturer", "HP", REG_SZ), ("SystemProductName", "OMEN by HP Gaming Laptop 16-wd0xxx", REG_SZ),
        ("BaseBoardManufacturer", "HP", REG_SZ), ("BaseBoardProduct", "8BA9", REG_SZ),
        ("BIOSVersion", "F.26", REG_SZ), ("BIOSReleaseDate", "04/18/2025", REG_SZ)]),
    ("HKLM", r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", [
        ("ProcessorNameString", "13th Gen Intel(R) Core(TM) i7-13620H", REG_SZ), ("~MHz", 2400, REG_DWORD),
        ("VendorIdentifier", "GenuineIntel", REG_SZ)]),
    ("HKCU", r"Software\Microsoft\DirectX\UserGpuPreferences", [
        (r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe",
         "GpuPreference=2;", REG_SZ),
        (r"C:\Program Files (x86)\Steam\steamapps\common\Deadlock\game\bin\win64\deadlock.exe",
         "GpuPreference=2;", REG_SZ),
        (r"C:\Program Files (x86)\Steam\steamapps\common\rocketleague\Binaries\Win64\RocketLeague.exe",
         "GpuPreference=2;", REG_SZ),
        (r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa\acs.exe", "GpuPreference=2;", REG_SZ)]),
    ("HKLM", r"SYSTEM\CurrentControlSet\Services\BEService", [
        ("Type", 16, REG_DWORD), ("Start", 3, REG_DWORD),
        ("ImagePath", r'"C:\Program Files (x86)\Common Files\BattlEye\BEService.exe"', REG_EXPAND_SZ)]),
    ("HKLM", r"SYSTEM\CurrentControlSet\Services\EasyAntiCheat", [
        ("Type", 16, REG_DWORD), ("Start", 3, REG_DWORD),
        ("ImagePath", r'"C:\Program Files (x86)\EasyAntiCheat\EasyAntiCheat.exe"', REG_EXPAND_SZ)]),
    ("HKLM", r"SYSTEM\CurrentControlSet\Services\EasyAntiCheat_EOS", [
        ("Type", 16, REG_DWORD), ("Start", 3, REG_DWORD),
        ("ImagePath", r'"C:\Program Files (x86)\EasyAntiCheat_EOS\EasyAntiCheat_EOS.exe"', REG_EXPAND_SZ)]),
    ("HKLM", r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity", [
        ("Enabled", 1, REG_DWORD)]),
    ("HKLM", r"SYSTEM\CurrentControlSet\Control\Power", [
        ("HibernateEnabled", 1, REG_DWORD), ("HiberFileType", 2, REG_DWORD)]),
    ("HKCU", r"Control Panel\Mouse", [
        ("MouseSpeed", "1", REG_SZ), ("MouseThreshold1", "6", REG_SZ), ("MouseThreshold2", "10", REG_SZ)]),
]
_PL_DEMO_REG = {}
for _h, _p, _vals in _PL_DEMO_REG_SRC:
    _PL_DEMO_REG[(_h, _p.lower())] = {"path": _p, "values": dict((n.lower(), (n, v, t)) for n, v, t in _vals)}
del _h, _p, _vals


def _pl_demo_paths(h):
    return [e["path"] for (hh, _x), e in _PL_DEMO_REG.items() if hh == h]


def reg_read(hive, path, name):
    """(exists, value, type). name '' = default value. 64-bit view always."""
    try:
        h = _pl_hive(hive)
    except ValueError:
        return False, None, None
    p = _pl_rpath(path)
    n = "" if name is None else str(name)
    if DRY_RUN:
        ov = plat_sim_get(_pl_regkey(h, p, n))
        if ov is not None:
            if ov.get("del"):
                return False, None, None
            return True, reg_from_jsonable(ov.get("v")), ov.get("t")
    if _PL_FAKE:
        e = _PL_DEMO_REG.get((h, p.lower()))
        if e and n.lower() in e["values"]:
            _n, v, t = e["values"][n.lower()]
            return True, copy.deepcopy(v), t
        return False, None, None
    try:
        with winreg.OpenKey(_pl_hkey(h), p, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            v, t = winreg.QueryValueEx(k, n)
            return True, v, t
    except FileNotFoundError:
        return False, None, None
    except OSError as e:
        log("reg_read %s\\%s\\%s: %s" % (h, p, n, e), level="warn")
        return False, None, None


def reg_write(hive, path, name, value, rtype):
    """Create the key if needed, write, then READ BACK. True only when the read-back matches."""
    try:
        h = _pl_hive(hive)
        v = _pl_reg_coerce(value, rtype)
    except (TypeError, ValueError) as e:
        log("reg_write refused %s\\%s\\%s: %s" % (hive, path, name, e), level="warn")
        return False
    p = _pl_rpath(path)
    n = "" if name is None else str(name)
    if not p:
        return False
    if DRY_RUN:
        plat_sim_set(_pl_regkey(h, p, n), {"v": reg_jsonable(v), "t": int(rtype), "n": n, "p": p, "h": h})
        return True
    try:
        with winreg.CreateKeyEx(_pl_hkey(h), p, 0, winreg.KEY_WRITE | winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            winreg.SetValueEx(k, n, 0, int(rtype), v)
    except OSError as e:
        log("reg_write %s\\%s\\%s failed: %s" % (h, p, n, e), level="warn")
        return False
    ok, back, t = reg_read(h, p, n)
    if not ok or int(t or 0) != int(rtype) or not _pl_reg_equal(back, v):
        log("reg_write %s\\%s\\%s: read-back mismatch (%r)" % (h, p, n, back), level="warn")
        return False
    return True


def reg_delete_value(hive, path, name):
    """True when the value is absent afterwards (already absent counts as success)."""
    try:
        h = _pl_hive(hive)
    except ValueError:
        return False
    p = _pl_rpath(path)
    n = "" if name is None else str(name)
    if DRY_RUN:
        plat_sim_set(_pl_regkey(h, p, n), {"del": True, "n": n, "p": p, "h": h})
        return True
    try:
        with winreg.OpenKey(_pl_hkey(h), p, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            winreg.DeleteValue(k, n)
    except FileNotFoundError:
        pass
    except OSError as e:
        log("reg_delete_value %s\\%s\\%s failed: %s" % (h, p, n, e), level="warn")
        return False
    return not reg_read(h, p, n)[0]


def _pl_sim_reg_entries(h, p=None):
    """Overlay entries for hive h (optionally exactly under path p)."""
    out = []
    for _k, v in plat_sim_items("reg|%s|" % h):
        if isinstance(v, dict) and (p is None or v.get("p", "").lower() == p.lower()):
            out.append(v)
    return out


def reg_key_exists(hive, path):
    try:
        h = _pl_hive(hive)
    except ValueError:
        return False
    p = _pl_rpath(path)
    if DRY_RUN:
        for e in _pl_sim_reg_entries(h):
            ep = e.get("p", "").lower()
            if not e.get("del") and (ep == p.lower() or ep.startswith(p.lower() + "\\")):
                return True
    if _PL_FAKE:
        pl = p.lower()
        return any(dp.lower() == pl or dp.lower().startswith(pl + "\\") for dp in _pl_demo_paths(h))
    try:
        with winreg.OpenKey(_pl_hkey(h), p, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            return True
    except OSError:
        return False


def reg_subkeys(hive, path):
    try:
        h = _pl_hive(hive)
    except ValueError:
        return []
    p = _pl_rpath(path)
    names = []
    if _PL_FAKE:
        cands = _pl_demo_paths(h)
    else:
        cands = []
        try:
            with winreg.OpenKey(_pl_hkey(h), p, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                i = 0
                while True:
                    try:
                        names.append(winreg.EnumKey(k, i))
                    except OSError:
                        break
                    i += 1
        except OSError:
            pass
    if DRY_RUN:
        cands = cands + [e.get("p", "") for e in _pl_sim_reg_entries(h) if not e.get("del")]
    prefix = (p.lower() + "\\") if p else ""
    seen = set(n.lower() for n in names)
    for c in cands:
        if c.lower().startswith(prefix) and len(c) > len(prefix):
            child = c[len(prefix):].split("\\", 1)[0]
            if child.lower() not in seen:
                seen.add(child.lower())
                names.append(child)
    return names


def reg_values(hive, path):
    """{name: (value, type)} for every value of the key (overlay applied in DRY_RUN)."""
    try:
        h = _pl_hive(hive)
    except ValueError:
        return {}
    p = _pl_rpath(path)
    out = {}
    if _PL_FAKE:
        e = _PL_DEMO_REG.get((h, p.lower()))
        if e:
            for _low, (n, v, t) in e["values"].items():
                out[n] = (copy.deepcopy(v), t)
    else:
        try:
            with winreg.OpenKey(_pl_hkey(h), p, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                i = 0
                while True:
                    try:
                        n, v, t = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    out[n] = (v, t)
                    i += 1
        except OSError:
            pass
    if DRY_RUN:
        for e in _pl_sim_reg_entries(h, p):
            n = e.get("n", "")
            for existing in list(out.keys()):
                if existing.lower() == n.lower():
                    del out[existing]
            if not e.get("del"):
                out[n] = (reg_from_jsonable(e.get("v")), e.get("t"))
    return out


def _pl_reg_file_line(n, v, t):
    def q(s):
        return '"%s"' % str(s).replace("\\", "\\\\").replace('"', '\\"')
    lhs = "@" if n == "" else q(n)
    if t == REG_DWORD:
        return "%s=dword:%08x" % (lhs, int(v) & 0xFFFFFFFF)
    if t == REG_SZ:
        return "%s=%s" % (lhs, q(v))
    if t == REG_QWORD:
        data = struct.pack("<Q", int(v) & 0xFFFFFFFFFFFFFFFF)
    elif t in (REG_EXPAND_SZ, REG_MULTI_SZ):
        s = "\x00".join(v) + "\x00\x00" if t == REG_MULTI_SZ else str(v) + "\x00"
        data = s.encode("utf-16-le")
    else:
        data = bytes(v or b"")
    hx = ",".join("%02x" % c for c in data)
    tag = "hex" if t == REG_BINARY else "hex(%x)" % int(t)
    return "%s=%s:%s" % (lhs, tag, hx)


def reg_export(full_key, dest_file):
    """reg.exe export of a whole key (read-only on the system). On Linux / demo writes a simulated .reg file
    with what VOLT believes the key holds. True when the file exists afterwards."""
    fk = str(full_key or "").replace("/", "\\").strip("\\")
    m = re.match(r"^(HKLM|HKCU|HKCR|HKU|HKCC|HKEY_LOCAL_MACHINE|HKEY_CURRENT_USER|HKEY_CLASSES_ROOT|HKEY_USERS|"
                 r"HKEY_CURRENT_CONFIG)(\\[^\"\r\n\x00]*)?$", fk, re.I)
    if not m:
        log("reg_export refused key %r" % full_key, level="warn")
        return False
    dest = os.path.abspath(str(dest_file))
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
    except OSError:
        return False
    if _PL_FAKE:
        h = _pl_hive(m.group(1))
        p = _pl_rpath(m.group(2) or "")
        lines = ["Windows Registry Editor Version 5.00", "", "; VOLT simulated export (demo or non-Windows)",
                 "[%s%s]" % (REG_HIVES[h], ("\\" + p) if p else "")]
        for n, (v, t) in sorted(reg_values(h, p).items()):
            try:
                lines.append(_pl_reg_file_line(n, v, t))
            except Exception:
                pass
        try:
            with open(dest, "w", encoding="utf-8") as f:
                f.write("\r\n".join(lines) + "\r\n")
            return True
        except OSError:
            return False
    rc, out, err = run([sys_exe("reg"), "export", fk, dest, "/y"], timeout=60)
    ok = rc == 0 and os.path.isfile(dest) and os.path.getsize(dest) > 0
    if not ok:
        log("reg_export %s failed rc=%s %s" % (fk, rc, (err or out).strip()[:200]), level="warn")
    return ok


# ---------------------------------------------------------------------------
# Power: schemes and indexes through powrprof (locale-free, AC and DC separate), overlay, source, platform
# ---------------------------------------------------------------------------

POWER_SCHEME_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
POWER_SCHEME_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
POWER_SCHEME_SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
POWER_SCHEME_ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
POWER_NO_SUBGROUP = "fea3413e-7e05-4911-9a71-700331f1c294"
POWER_PERSONALITY = "245d8541-3943-4422-b025-13a784f679b7"
POWER_SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
POWER_OVERLAYS = {"best_efficiency": "961cc777-2547-4f9d-8174-7d86181b8a7a",
                  "balanced": "00000000-0000-0000-0000-000000000000",
                  "better_performance": "3af9b8d9-7c97-431d-ad78-34a8bfea439f",
                  "best_performance": "ded574b5-45a0-4f42-8737-46345c09c238"}
POWER_EFFECTIVE_MODES = {0: "battery_saver", 1: "better_battery", 2: "balanced", 3: "high_performance",
                         4: "max_performance", 5: "game_mode", 6: "mixed_reality"}

# Balanced defaults as seen on a laptop like his: (sub, setting) -> (ac, dc)
_PL_DEMO_POWER = {
    (POWER_SUB_PROCESSOR, "893dee8e-2bef-41e0-89c6-b55d0929964c"): (5, 5),        # minimum processor state
    (POWER_SUB_PROCESSOR, "bc5038f7-23e0-4960-96da-33abaf5935ec"): (100, 100),    # maximum processor state
    (POWER_SUB_PROCESSOR, "be337238-0d82-4146-a960-4f3749d470c7"): (2, 2),        # boost mode aggressive
    ("2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"): (1, 1),  # USB suspend
    ("501a4d13-42af-4429-9fd1-a8218c268e20", "ee12f906-d277-404b-b6da-e5fa1a576df5"): (1, 2),  # PCIe ASPM
    (POWER_NO_SUBGROUP, POWER_PERSONALITY): (2, 2),                                # personality: balanced
}


def _pl_norm_guid(s):
    if s is None:
        return None
    try:
        return str(uuid.UUID(str(s).strip().strip("{}")))
    except ValueError:
        return None


def _pl_scheme(scheme):
    if scheme is None or str(scheme).lower() in ("", "active", "current", "scheme_current"):
        return power_active_scheme()
    return _pl_norm_guid(scheme)


def _pl_localfree(p):
    try:
        _pl_fn("kernel32", "LocalFree", ctypes.c_void_p, [ctypes.c_void_p])(p)
    except Exception:
        pass


def _pl_pp_guid_out(fname, *args):
    """Call a powrprof function whose last argument is GUID** allocated by Windows (freed with LocalFree)."""
    p = ctypes.c_void_p()
    f = _pl_fn("powrprof", fname, W_DWORD, [ctypes.c_void_p] * (len(args) + 1))
    rc = f(*(list(args) + [ctypes.byref(p)]))
    if rc or not p.value:
        return None
    try:
        return w_guid_str(W_GUID.from_address(p.value))
    finally:
        _pl_localfree(p)


def power_active_scheme():
    """Active power scheme GUID (lowercase) or None."""
    if DRY_RUN:
        v = plat_sim_get("pow|active")
        if v:
            return v
    if _PL_FAKE:
        return POWER_SCHEME_BALANCED
    try:
        return _pl_pp_guid_out("PowerGetActiveScheme", None)
    except Exception:
        log_exc("power_active_scheme")
        return None


def power_set_active_scheme(guid):
    g = _pl_norm_guid(guid)
    if not g:
        return False
    if DRY_RUN:
        plat_sim_set("pow|active", g)
        return True
    try:
        rc = _pl_fn("powrprof", "PowerSetActiveScheme", W_DWORD, [ctypes.c_void_p, ctypes.c_void_p])(
            None, ctypes.byref(w_guid(g)))
        if rc:
            log("PowerSetActiveScheme %s rc=%s" % (g, rc), level="warn")
    except Exception:
        log_exc("power_set_active_scheme")
        return False
    return (power_active_scheme() or "").lower() == g


def power_duplicate_scheme(guid):
    """Duplicate a scheme (e.g. Balanced). Returns the new GUID or None."""
    g = _pl_norm_guid(guid)
    if not g:
        return None
    if DRY_RUN:
        new = str(uuid.uuid4())
        lst = plat_sim_get("pow|schemes", []) or []
        lst.append({"guid": new, "name": "VOLT (copy of %s)" % g[:8], "source": g})
        plat_sim_set("pow|schemes", lst)
        return new
    try:
        return _pl_pp_guid_out("PowerDuplicateScheme", None, ctypes.byref(w_guid(g)))
    except Exception:
        log_exc("power_duplicate_scheme")
        return None


def _pl_power_friendly_name(scheme):
    try:
        f = _pl_fn("powrprof", "PowerReadFriendlyName", W_DWORD, [ctypes.c_void_p] * 6)
        g = w_guid(scheme)
        size = W_DWORD(0)
        f(None, ctypes.byref(g), None, None, None, ctypes.byref(size))
        n = max(int(size.value), 2)
        buf = ctypes.create_string_buffer(n)
        size = W_DWORD(n)
        if f(None, ctypes.byref(g), None, None, buf, ctypes.byref(size)):
            return ""
        return buf.raw[:size.value].decode("utf-16-le", "replace").split("\x00", 1)[0]
    except Exception:
        return ""


def power_schemes():
    """[{guid, name, active}] (names from PowerReadFriendlyName, so no code page issue)."""
    act = (power_active_scheme() or "").lower()
    out = []
    if _PL_FAKE:
        out.append({"guid": POWER_SCHEME_BALANCED, "name": "Balanced"})
    else:
        try:
            f = _pl_fn("powrprof", "PowerEnumerate", W_DWORD,
                       [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, W_DWORD, ctypes.c_void_p,
                        ctypes.c_void_p])
            for i in range(64):
                buf = (W_BYTE * 16)()
                size = W_DWORD(16)
                if f(None, None, None, 16, i, buf, ctypes.byref(size)):  # 16 = ACCESS_SCHEME; 259 = no more items
                    break
                g = w_guid_str(W_GUID.from_buffer_copy(bytes(buf)))
                out.append({"guid": g, "name": _pl_power_friendly_name(g)})
        except Exception:
            log_exc("power_schemes")
    if DRY_RUN:
        for s in plat_sim_get("pow|schemes", []) or []:
            out.append({"guid": s.get("guid"), "name": s.get("name")})
    for s in out:
        s["active"] = (s.get("guid") or "").lower() == act
    return out


def power_read_index(scheme, sub, setting, ac=True):
    """Value index of one power setting (AC or DC, separately). None when unknown. scheme None = active."""
    sch = _pl_scheme(scheme)
    sub_g = _pl_norm_guid(sub) if sub else None
    set_g = _pl_norm_guid(setting)
    if not sch or not set_g:
        return None
    key = "pow|%s|%s|%s|%s" % (sch, sub_g or "", set_g, "ac" if ac else "dc")
    if DRY_RUN:
        v = plat_sim_get(key)
        if v is not None:
            return int(v)
    if _PL_FAKE:
        d = _PL_DEMO_POWER.get((sub_g or "", set_g))
        return None if d is None else d[0 if ac else 1]
    try:
        val = W_DWORD()
        f = _pl_fn("powrprof", "PowerReadACValueIndex" if ac else "PowerReadDCValueIndex", W_DWORD,
                   [ctypes.c_void_p] * 5)
        gs, gset = w_guid(sch), w_guid(set_g)
        gsub = w_guid(sub_g) if sub_g else None
        rc = f(None, ctypes.byref(gs), ctypes.byref(gsub) if gsub is not None else None, ctypes.byref(gset),
               ctypes.byref(val))
        return int(val.value) if rc == 0 else None
    except Exception:
        log_exc("power_read_index")
        return None


def power_write_index(scheme, sub, setting, value, ac=True):
    """Write ONE side (AC or DC), re-apply the scheme if active, read back. True only when the read-back matches."""
    sch = _pl_scheme(scheme)
    sub_g = _pl_norm_guid(sub) if sub else None
    set_g = _pl_norm_guid(setting)
    try:
        v = int(value)
    except (TypeError, ValueError):
        return False
    if not sch or not set_g or not 0 <= v <= 0xFFFFFFFF:
        return False
    if DRY_RUN:
        plat_sim_set("pow|%s|%s|%s|%s" % (sch, sub_g or "", set_g, "ac" if ac else "dc"), v)
        return True
    try:
        f = _pl_fn("powrprof", "PowerWriteACValueIndex" if ac else "PowerWriteDCValueIndex", W_DWORD,
                   [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, W_DWORD])
        gs, gset = w_guid(sch), w_guid(set_g)
        gsub = w_guid(sub_g) if sub_g else None
        rc = f(None, ctypes.byref(gs), ctypes.byref(gsub) if gsub is not None else None, ctypes.byref(gset), v)
        if rc:
            log("power_write_index rc=%s (%s %s %s)" % (rc, sch, set_g, "AC" if ac else "DC"), level="warn")
            return False
        if sch == (power_active_scheme() or "").lower():
            # Microsoft: changes to the active scheme take effect only after PowerSetActiveScheme
            _pl_fn("powrprof", "PowerSetActiveScheme", W_DWORD, [ctypes.c_void_p, ctypes.c_void_p])(
                None, ctypes.byref(gs))
    except Exception:
        log_exc("power_write_index")
        return False
    return power_read_index(sch, sub_g, set_g, ac) == v


def power_scheme_personality(guid=None):
    """'balanced' | 'high' | 'saver' | None. A Balanced-derived plan keeps the Windows power mode slider."""
    v = power_read_index(guid, POWER_NO_SUBGROUP, POWER_PERSONALITY, ac=True)
    return {0: "saver", 1: "high", 2: "balanced"}.get(v)


def _pl_overlay_key(guid):
    g = (_pl_norm_guid(guid) or "").lower()
    for k, v in POWER_OVERLAYS.items():
        if v == g:
            return k
    return None


def power_effective_mode(timeout=1.0):
    """Documented read of the mode in effect (Energy Saver / Game Mode overrides included):
    'battery_saver'|'better_battery'|'balanced'|'high_performance'|'max_performance'|'game_mode'|... or None."""
    if _PL_FAKE:
        k = plat_sim_get("pow|overlay") or "best_performance"
        return {"best_performance": "max_performance", "best_efficiency": "better_battery"}.get(k, "balanced")
    try:
        pp = _pl_dll("powrprof")
        reg = getattr(pp, "PowerRegisterForEffectivePowerModeNotifications", None)
        unreg = getattr(pp, "PowerUnregisterFromEffectivePowerModeNotifications", None)
        if reg is None or unreg is None:
            return None
        cbtype = ctypes.WINFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p)
        got = []
        ev = threading.Event()

        def _cb(mode, ctx):
            got.append(int(mode))
            ev.set()
        cb = cbtype(_cb)  # keep a reference until unregistered
        reg.restype = ctypes.c_long
        reg.argtypes = [W_DWORD, cbtype, ctypes.c_void_p, ctypes.c_void_p]
        unreg.restype = ctypes.c_long
        unreg.argtypes = [ctypes.c_void_p]
        h = ctypes.c_void_p()
        rc = reg(2, cb, None, ctypes.byref(h))          # EFFECTIVE_POWER_MODE_V2
        if rc != 0:
            rc = reg(1, cb, None, ctypes.byref(h))      # V1 on older builds
            if rc != 0:
                return None
        ev.wait(timeout)
        unreg(h)
        return POWER_EFFECTIVE_MODES.get(got[-1]) if got else None
    except Exception:
        log_exc("power_effective_mode")
        return None


def power_overlay_get():
    """{'key': best_performance|better_performance|balanced|best_efficiency|None, 'guid', 'effective',
    'ac_key', 'dc_key'}. The power mode exists only on Balanced-derived plans."""
    res = {"key": None, "guid": None, "effective": None, "ac_key": None, "dc_key": None}
    if DRY_RUN:
        k = plat_sim_get("pow|overlay")
        if k:
            res.update(key=k, guid=POWER_OVERLAYS.get(k), ac_key=k)
            if _PL_FAKE:
                res["effective"] = power_effective_mode()
                return res
    if _PL_FAKE:
        res.update(key="best_performance", guid=POWER_OVERLAYS["best_performance"], ac_key="best_performance",
                   dc_key="balanced", effective="max_performance")
        return res
    if not res["guid"]:
        try:
            pp = _pl_dll("powrprof")
            for fn in ("PowerGetActualOverlayScheme", "PowerGetEffectiveOverlayScheme"):
                f = getattr(pp, fn, None)
                if f is None:
                    continue
                f.restype = W_DWORD
                f.argtypes = [ctypes.c_void_p]
                g = W_GUID()
                if f(ctypes.byref(g)) == 0:
                    res["guid"] = w_guid_str(g)
                    res["key"] = _pl_overlay_key(res["guid"])
                    break
        except Exception:
            log_exc("power_overlay_get")
    for nm, field in (("ActiveOverlayAcPowerScheme", "ac_key"), ("ActiveOverlayDcPowerScheme", "dc_key")):
        ok, v, _t = reg_read("HKLM", r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes", nm)
        if ok and v and not res.get(field):
            res[field] = _pl_overlay_key(v)
    res["effective"] = power_effective_mode()
    return res


def power_overlay_set(key):
    """Set the Windows power mode (current power source). Read back; True only if it took."""
    guid = POWER_OVERLAYS.get(str(key))
    if not guid:
        return False
    if DRY_RUN:
        plat_sim_set("pow|overlay", str(key))
        return True
    try:
        f = getattr(_pl_dll("powrprof"), "PowerSetActiveOverlayScheme", None)
        if f is None:
            return False
        f.restype = W_DWORD
        f.argtypes = [W_GUID]  # GUID by value
        rc = f(w_guid(guid))
        if rc:
            log("PowerSetActiveOverlayScheme rc=%s" % rc, level="warn")
            return False
    except Exception:
        log_exc("power_overlay_set")
        return False
    back = power_overlay_get().get("key")
    same = {"balanced", "better_performance"}
    return back == key or (back in same and key in same)


class W_SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", W_BYTE), ("BatteryFlag", W_BYTE), ("BatteryLifePercent", W_BYTE),
                ("SystemStatusFlag", W_BYTE), ("BatteryLifeTime", W_DWORD), ("BatteryFullLifeTime", W_DWORD)]


def power_source():
    """{on_ac, battery_pct, has_battery, energy_saver}. GetSystemPowerStatus, no psutil."""
    if _PL_FAKE:
        return {"on_ac": True, "battery_pct": 100, "has_battery": True, "energy_saver": False}
    res = {"on_ac": None, "battery_pct": None, "has_battery": None, "energy_saver": None}
    try:
        s = W_SYSTEM_POWER_STATUS()
        if not _pl_fn("kernel32", "GetSystemPowerStatus", W_BOOL, [ctypes.c_void_p])(ctypes.byref(s)):
            return res
        unknown = s.BatteryFlag == 255
        no_batt = (not unknown) and bool(s.BatteryFlag & 128)
        on_ac = {0: False, 1: True}.get(int(s.ACLineStatus))
        if on_ac is None and no_batt:
            on_ac = True
        res.update(on_ac=on_ac, has_battery=None if unknown else (not no_batt),
                   battery_pct=None if (no_batt or s.BatteryLifePercent == 255) else int(s.BatteryLifePercent),
                   energy_saver=bool(s.SystemStatusFlag & 1))
    except Exception:
        log_exc("power_source")
    return res


class W_BATTERY_REPORTING_SCALE(ctypes.Structure):
    _fields_ = [("Granularity", W_DWORD), ("Capacity", W_DWORD)]


class W_SYSTEM_POWER_CAPABILITIES(ctypes.Structure):
    _fields_ = [(n, W_BYTE) for n in (
        "PowerButtonPresent", "SleepButtonPresent", "LidPresent", "SystemS1", "SystemS2", "SystemS3",
        "SystemS4", "SystemS5", "HiberFilePresent", "FullWake", "VideoDimPresent", "ApmPresent", "UpsPresent",
        "ThermalControl", "ProcessorThrottle", "ProcessorMinThrottle", "ProcessorMaxThrottle", "FastSystemS4",
        "Hiberboot", "WakeAlarmPresent", "AoAc", "DiskSpinDown", "HiberFileType", "AoAcConnectivitySupported")] + [
        ("spare3", W_BYTE * 6), ("SystemBatteriesPresent", W_BYTE), ("BatteriesAreShortTerm", W_BYTE),
        ("BatteryScale", W_BATTERY_REPORTING_SCALE * 3), ("AcOnLineWake", ctypes.c_int32),
        ("SoftLidWake", ctypes.c_int32), ("RtcWake", ctypes.c_int32), ("MinDeviceWakeState", ctypes.c_int32),
        ("DefaultLowLatencyWake", ctypes.c_int32)]


_PL_PLATFORM = {"v": None}


def power_platform():
    """{laptop, modern_standby, role, ups, lid}. Laptop = lid, FADT role Mobile/Slate, or a real battery."""
    if _PL_PLATFORM["v"] is not None:
        return dict(_PL_PLATFORM["v"])
    if _PL_FAKE:
        res = {"laptop": True, "modern_standby": True, "role": 2, "ups": False, "lid": True}
    else:
        res = {"laptop": None, "modern_standby": None, "role": None, "ups": None, "lid": None}
        try:
            caps = W_SYSTEM_POWER_CAPABILITIES()
            ok = bool(_pl_fn("powrprof", "GetPwrCapabilities", W_BYTE, [ctypes.c_void_p])(ctypes.byref(caps)))
            role = int(_pl_fn("powrprof", "PowerDeterminePlatformRoleEx", ctypes.c_int, [W_DWORD])(2))
            real_batt = ok and caps.SystemBatteriesPresent and not caps.BatteriesAreShortTerm
            res = {"laptop": bool((ok and caps.LidPresent) or role in (2, 8) or real_batt),
                   "modern_standby": bool(ok and caps.AoAc), "role": role, "ups": bool(ok and caps.UpsPresent),
                   "lid": bool(ok and caps.LidPresent)}
        except Exception:
            log_exc("power_platform")
    _PL_PLATFORM["v"] = res
    return dict(res)


# ---------------------------------------------------------------------------
# Services through the Service Control Manager API (no psutil, no sc.exe text)
# ---------------------------------------------------------------------------

SERVICE_START_NAMES = {0: "boot", 1: "system", 2: "automatic", 3: "manual", 4: "disabled"}
SERVICE_STATE_NAMES = {1: "stopped", 2: "start_pending", 3: "stop_pending", 4: "running", 5: "continue_pending",
                       6: "pause_pending", 7: "paused"}
_PL_SVC_RE = re.compile(r"^[A-Za-z0-9_.$@ \-]{1,256}$")


class W_QUERY_SERVICE_CONFIGW(ctypes.Structure):
    _fields_ = [("dwServiceType", W_DWORD), ("dwStartType", W_DWORD), ("dwErrorControl", W_DWORD),
                ("lpBinaryPathName", ctypes.c_wchar_p), ("lpLoadOrderGroup", ctypes.c_wchar_p),
                ("dwTagId", W_DWORD), ("lpDependencies", ctypes.c_void_p),
                ("lpServiceStartName", ctypes.c_wchar_p), ("lpDisplayName", ctypes.c_wchar_p)]


class W_SERVICE_STATUS_PROCESS(ctypes.Structure):
    _fields_ = [(n, W_DWORD) for n in ("dwServiceType", "dwCurrentState", "dwControlsAccepted",
                                       "dwWin32ExitCode", "dwServiceSpecificExitCode", "dwCheckPoint",
                                       "dwWaitHint", "dwProcessId", "dwServiceFlags")]


class W_SERVICE_STATUS(ctypes.Structure):
    _fields_ = [(n, W_DWORD) for n in ("dwServiceType", "dwCurrentState", "dwControlsAccepted",
                                       "dwWin32ExitCode", "dwServiceSpecificExitCode", "dwCheckPoint",
                                       "dwWaitHint")]


_PL_DEMO_SERVICES = {  # from his v2 scan (2026-09-30) + anti-cheat services present on his laptop
    "diagtrack": ("DiagTrack", "Connected User Experiences and Telemetry", "automatic", "running", False, 6328),
    "dmwappushservice": ("dmwappushservice", "Device Management Wireless Application Protocol (WAP) Push message "
                         "Routing Service", "manual", "stopped", False, None),
    "retaildemo": ("RetailDemo", "Retail Demo Service", "manual", "stopped", False, None),
    "mapsbroker": ("MapsBroker", "Downloaded Maps Manager", "automatic", "stopped", True, None),
    "hptouchpointanalyticsservice": ("HpTouchpointAnalyticsService", "HP Insights Analytics", "automatic",
                                     "running", False, 4044),
    "trkwks": ("TrkWks", "Distributed Link Tracking Client", "automatic", "running", False, 6792),
    "sysmain": ("SysMain", "SysMain", "automatic", "running", False, 3792),
    "wsearch": ("WSearch", "Windows Search", "disabled", "stopped", False, None),
    "beservice": ("BEService", "BattlEye Service", "manual", "stopped", False, None),
    "easyanticheat": ("EasyAntiCheat", "EasyAntiCheat", "manual", "stopped", False, None),
    "easyanticheat_eos": ("EasyAntiCheat_EOS", "EasyAntiCheat (Epic Online Services)", "manual", "stopped",
                          False, None),
    "hpsysinfocap": ("HPSysInfoCap", "HP System Info HSA Service", "automatic", "running", False, 5120),
    "hpappservices": ("HPAppHelperCap", "HP App Helper HSA Service", "automatic", "running", False, 5200),
    "wuauserv": ("wuauserv", "Windows Update", "manual", "running", False, 7012),
    "vss": ("VSS", "Volume Shadow Copy", "manual", "stopped", False, None),
}


def _pl_svc_base(name):
    return {"name": name, "display": None, "exists": False, "start": None, "delayed": False, "status": None,
            "pid": None, "trigger_start": False, "per_user": False, "kind": None, "binary": None}


def _pl_scm_open(name, access):
    """(scm, service) handles or (scm, None). Caller closes both with _pl_scm_close."""
    open_scm = _pl_fn("advapi32", "OpenSCManagerW", ctypes.c_void_p, [ctypes.c_wchar_p, ctypes.c_wchar_p, W_DWORD])
    open_svc = _pl_fn("advapi32", "OpenServiceW", ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_wchar_p, W_DWORD])
    scm = open_scm(None, None, 0x0001)  # SC_MANAGER_CONNECT
    if not scm:
        return None, None
    h = open_svc(scm, name, access)
    return scm, (h or None)


def _pl_scm_close(*handles):
    try:
        f = _pl_fn("advapi32", "CloseServiceHandle", W_BOOL, [ctypes.c_void_p])
        for h in handles:
            if h:
                f(h)
    except Exception:
        pass


def _pl_scm_cfg2_dword(h, level):
    f = _pl_fn("advapi32", "QueryServiceConfig2W", W_BOOL,
               [ctypes.c_void_p, W_DWORD, ctypes.c_void_p, W_DWORD, ctypes.c_void_p])
    need = W_DWORD(0)
    f(h, level, None, 0, ctypes.byref(need))
    buf = (W_BYTE * max(int(need.value), 16))()
    if not f(h, level, buf, len(buf), ctypes.byref(need)):
        return 0
    return W_DWORD.from_buffer(buf).value  # level 3: fDelayedAutostart, level 8: cTriggers (first field)


def _pl_scm_status(h):
    st = W_SERVICE_STATUS_PROCESS()
    need = W_DWORD(0)
    f = _pl_fn("advapi32", "QueryServiceStatusEx", W_BOOL,
               [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, W_DWORD, ctypes.c_void_p])
    if not f(h, 0, ctypes.byref(st), ctypes.sizeof(st), ctypes.byref(need)):  # SC_STATUS_PROCESS_INFO
        return None, None
    return int(st.dwCurrentState), (int(st.dwProcessId) or None)


def _pl_scm_info(name):
    scm, h = None, None
    try:
        scm, h = _pl_scm_open(name, 0x0001 | 0x0004)  # QUERY_CONFIG | QUERY_STATUS
        if not h:
            return None  # 1060: does not exist
        q = _pl_fn("advapi32", "QueryServiceConfigW", W_BOOL, [ctypes.c_void_p, ctypes.c_void_p, W_DWORD,
                                                               ctypes.c_void_p])
        need = W_DWORD(0)
        q(h, None, 0, ctypes.byref(need))
        buf = (W_BYTE * max(int(need.value), ctypes.sizeof(W_QUERY_SERVICE_CONFIGW)))()
        if not q(h, buf, len(buf), ctypes.byref(need)):
            return None
        c = W_QUERY_SERVICE_CONFIGW.from_buffer(buf)
        state, pid = _pl_scm_status(h)
        start = SERVICE_START_NAMES.get(int(c.dwStartType), str(c.dwStartType))
        stype = int(c.dwServiceType)
        info = _pl_svc_base(name)
        info.update(display=c.lpDisplayName or name, exists=True, start=start,
                    delayed=start == "automatic" and bool(_pl_scm_cfg2_dword(h, 3)),
                    trigger_start=_pl_scm_cfg2_dword(h, 8) > 0, per_user=bool(stype & 0x40),
                    kind="driver" if stype & 0x3 else "service", binary=c.lpBinaryPathName,
                    status=SERVICE_STATE_NAMES.get(state, None if state is None else str(state)), pid=pid)
        return info
    except Exception:
        log_exc("service_info %s" % name)
        return None
    finally:
        _pl_scm_close(h, scm)


def service_info(name):
    """{name, display, exists, start, delayed, status, pid, trigger_start, per_user, kind, binary}.
    'delayed' is reported only for automatic services (Windows ignores the flag otherwise)."""
    n = str(name or "")
    if not _PL_SVC_RE.match(n):
        return _pl_svc_base(n)
    info = None
    if _PL_FAKE:
        d = _PL_DEMO_SERVICES.get(n.lower())
        if d:
            info = _pl_svc_base(d[0])
            info.update(display=d[1], exists=True, start=d[2], status=d[3], delayed=d[4] and d[2] == "automatic",
                        pid=d[5], kind="service")
    else:
        info = _pl_scm_info(n)
    if info is None:
        info = _pl_svc_base(n)
    if DRY_RUN and info.get("exists"):
        ov = plat_sim_get("svc|" + n.lower())
        if ov:
            info.update(ov)
    return info


def _pl_start_code(start):
    if isinstance(start, int) and 0 <= start <= 4:
        return start
    s = str(start or "").strip().lower()
    alias = {"auto": 2, "automatic": 2, "delayed": 2, "delayed-auto": 2, "manual": 3, "demand": 3, "disabled": 4,
             "boot": 0, "system": 1}
    if s in alias:
        return alias[s]
    if s.isdigit() and 0 <= int(s) <= 4:
        return int(s)
    return None


def service_set_start(name, start, delayed=None):
    """Set the start type ('automatic'|'manual'|'disabled'|0-4) and optionally the delayed flag (automatic only).
    SCM API first; if access is denied, the registry Start value (applies after restart). Read back."""
    n = str(name or "")
    code = _pl_start_code(start)
    if code is None or not _PL_SVC_RE.match(n):
        return False
    if str(start).lower() in ("delayed", "delayed-auto") and delayed is None:
        delayed = True
    if DRY_RUN:
        if not service_info(n).get("exists"):
            return False
        ov = plat_sim_get("svc|" + n.lower()) or {}
        ov["start"] = SERVICE_START_NAMES[code]
        if code != 2:
            ov["delayed"] = False
        elif delayed is not None:
            ov["delayed"] = bool(delayed)
        plat_sim_set("svc|" + n.lower(), ov)
        return True
    via = None
    scm, h = None, None
    try:
        scm, h = _pl_scm_open(n, 0x0002 | 0x0001)  # CHANGE_CONFIG | QUERY_CONFIG
        if h:
            chg = _pl_fn("advapi32", "ChangeServiceConfigW", W_BOOL,
                         [ctypes.c_void_p, W_DWORD, W_DWORD, W_DWORD] + [ctypes.c_void_p] * 7)
            if chg(h, 0xFFFFFFFF, code, 0xFFFFFFFF, None, None, None, None, None, None, None):
                via = "scm"
                if delayed is not None and code == 2:
                    flag = ctypes.c_int32(1 if delayed else 0)
                    chg2 = _pl_fn("advapi32", "ChangeServiceConfig2W", W_BOOL, [ctypes.c_void_p, W_DWORD,
                                                                                 ctypes.c_void_p])
                    if not chg2(h, 3, ctypes.byref(flag)):
                        log("ChangeServiceConfig2W(delayed) %s error %s" % (n, _pl_lasterr()), level="warn")
            else:
                err = _pl_lasterr()
                log("ChangeServiceConfigW %s error %s" % (n, err), level="warn")
                if err == 5:
                    via = "registry"
        else:
            err = _pl_lasterr()
            if err == 5:
                via = "registry"
    except Exception:
        log_exc("service_set_start %s" % n)
    finally:
        _pl_scm_close(h, scm)
    if via == "registry":
        # protected services refuse the SCM call even elevated; the Start value is what services.exe reads at boot
        key = "SYSTEM\\CurrentControlSet\\Services\\" + n
        if not reg_key_exists("HKLM", key) or not reg_write("HKLM", key, "Start", code, REG_DWORD):
            return False
        if delayed is not None and code == 2:
            reg_write("HKLM", key, "DelayedAutostart", 1 if delayed else 0, REG_DWORD)
        log("service %s: start type written to the registry, applies after restart" % n, level="warn")
        return reg_read("HKLM", key, "Start")[1] == code
    if via != "scm":
        return False
    after = service_info(n)
    good = after.get("start") == SERVICE_START_NAMES[code]
    if good and delayed is not None and code == 2:
        good = bool(after.get("delayed")) == bool(delayed)
    if not good:
        log("service_set_start %s: read-back %r" % (n, after.get("start")), level="warn")
    return bool(good)


def _pl_svc_wait(h, want, seconds=20.0):
    end = time.time() + seconds
    state = None
    while time.time() < end:
        state, _pid = _pl_scm_status(h)
        if state == want:
            return True
        time.sleep(0.25)
    return state == want


def service_stop(name):
    """Stop and wait (up to 20 s) until it is really stopped. Already stopped = True."""
    n = str(name or "")
    if not _PL_SVC_RE.match(n):
        return False
    if DRY_RUN:
        if not service_info(n).get("exists"):
            return False
        ov = plat_sim_get("svc|" + n.lower()) or {}
        ov.update(status="stopped", pid=None)
        plat_sim_set("svc|" + n.lower(), ov)
        return True
    scm, h = None, None
    try:
        scm, h = _pl_scm_open(n, 0x0020 | 0x0004)  # STOP | QUERY_STATUS
        if not h:
            return False
        st = W_SERVICE_STATUS()
        ok = _pl_fn("advapi32", "ControlService", W_BOOL, [ctypes.c_void_p, W_DWORD, ctypes.c_void_p])(
            h, 1, ctypes.byref(st))
        if not ok:
            err = _pl_lasterr()
            if err != 1062:  # ERROR_SERVICE_NOT_ACTIVE
                log("service_stop %s error %s" % (n, err), level="warn")  # 1051 dependents running, 5 denied
                return False
        return _pl_svc_wait(h, 1)
    except Exception:
        log_exc("service_stop %s" % n)
        return False
    finally:
        _pl_scm_close(h, scm)


def service_start(name):
    """Start and wait (up to 20 s) until running. Already running = True."""
    n = str(name or "")
    if not _PL_SVC_RE.match(n):
        return False
    if DRY_RUN:
        info = service_info(n)
        if not info.get("exists") or info.get("start") == "disabled":
            return False
        ov = plat_sim_get("svc|" + n.lower()) or {}
        ov.update(status="running")
        plat_sim_set("svc|" + n.lower(), ov)
        return True
    scm, h = None, None
    try:
        scm, h = _pl_scm_open(n, 0x0010 | 0x0004)  # START | QUERY_STATUS
        if not h:
            return False
        ok = _pl_fn("advapi32", "StartServiceW", W_BOOL, [ctypes.c_void_p, W_DWORD, ctypes.c_void_p])(h, 0, None)
        if not ok:
            err = _pl_lasterr()
            if err != 1056:  # ERROR_SERVICE_ALREADY_RUNNING
                log("service_start %s error %s" % (n, err), level="warn")  # 1058 = disabled
                return False
        return _pl_svc_wait(h, 4)
    except Exception:
        log_exc("service_start %s" % n)
        return False
    finally:
        _pl_scm_close(h, scm)


# ---------------------------------------------------------------------------
# NVIDIA: nvidia-smi discovery, field probing, parsing ([N/A] / Not Supported -> None)
# ---------------------------------------------------------------------------

NVSMI_REASON_BITS = {0x1: "gpu_idle", 0x2: "app_clocks", 0x4: "sw_power_cap", 0x8: "hw_slowdown", 0x10: "sync_boost",
                  0x20: "sw_thermal", 0x40: "hw_thermal", 0x80: "hw_power_brake", 0x100: "display_clock"}
_PL_NV = {"path": None, "path_done": False, "supported": None, "supported_done": False, "good": set(),
          "bad": set(), "info": None, "info_t": 0.0}
_PL_NV_LOCK = threading.RLock()
_PL_NV_FIELD_RE = re.compile(r"^[a-z0-9_.\[\]]{1,64}$")
_PL_NV_NA = ("[n/a]", "n/a", "[not supported]", "not supported", "[unknown error]", "unknown error",
             "[insufficient permissions]", "insufficient permissions", "[gpu is lost]", "gpu is lost",
             "[requested functionality has been deprecated]", "nan", "")
_PL_DEMO_NVSMI = r"C:\Windows\System32\nvidia-smi.exe"


def nvsmi_path():
    """System32 first (DCH drivers), then the classic NVSMI folder, then the DriverStore. Never PATH on Windows
    (user-writable folders on PATH could plant a fake nvidia-smi that VOLT would run elevated)."""
    with _PL_NV_LOCK:
        if _PL_NV["path_done"]:
            return _PL_NV["path"]
        path = None
        if _PL_FAKE:
            path = _PL_DEMO_NVSMI
        else:
            sysdir = _pl_system32()
            cands = [sysdir + "\\nvidia-smi.exe",
                     os.path.join(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or
                                  "C:\\Program Files", "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe")]
            for c in cands:
                if os.path.isfile(c):
                    path = c
                    break
            if not path:
                hits = glob.glob(os.path.join(sysdir, "DriverStore", "FileRepository", "nv*", "nvidia-smi.exe"))
                hits = [h for h in hits if os.path.isfile(h)]
                if hits:
                    path = max(hits, key=lambda x: os.path.getmtime(x))
        _PL_NV["path"] = path
        _PL_NV["path_done"] = True
        return path


def nvsmi_value(s):
    """One nvidia-smi CSV cell -> int | float | str | None. [N/A], Not Supported, errors -> None."""
    if s is None:
        return None
    t = str(s).strip().strip('"').strip()
    low = t.lower()
    if low in _PL_NV_NA or low.startswith("[n/a") or "not supported" in low or low.startswith("[unknown"):
        return None
    if re.match(r"^-?\d+$", t):
        return int(t)
    if re.match(r"^-?\d+\.\d+$", t):
        return float(t)
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*(W|MHz|MiB|KiB|GiB|%|C|ms|us)$", t)  # when 'nounits' was not used
    if m:
        return float(m.group(1)) if "." in m.group(1) else int(m.group(1))
    return t


def nvsmi_parse_csv(text, fields):
    """Parse '--format=csv,noheader,nounits' output: one dict per GPU line, keyed by the field names given.
    Lines whose column count does not match (error messages) are skipped."""
    out = []
    for line in str(text or "").splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            row = next(csv.reader([line], skipinitialspace=True))
        except Exception:
            continue
        if len(row) != len(fields):
            continue
        out.append(dict((f, nvsmi_value(v)) for f, v in zip(fields, row)))
    return out


def nvsmi_parse_help(text):
    """Field names listed by 'nvidia-smi --help-query-gpu' (lines like '"clocks.max.graphics" or "clocks.max.gr"')."""
    names = set()
    for line in str(text or "").splitlines():
        s = line.strip()
        if s.startswith('"'):
            for tok in re.findall(r'"([A-Za-z0-9_.\[\]]+)"', s):
                names.add(tok)
    return names


def nvsmi_supported_fields():
    """Set of query fields this driver accepts, or None when it could not be read."""
    with _PL_NV_LOCK:
        if _PL_NV["supported_done"]:
            return _PL_NV["supported"]
        _PL_NV["supported_done"] = True
        path = nvsmi_path()
        if _PL_FAKE or not path:
            return None
        rc, out, _err = run([path, "--help-query-gpu"], timeout=15, quiet=True)
        names = nvsmi_parse_help(out) if rc == 0 else set()
        _PL_NV["supported"] = names if len(names) > 20 else None
        return _PL_NV["supported"]


def nvsmi_filter_fields(fields):
    """Keep only fields the driver accepts (one invalid field makes nvidia-smi reject the whole query).
    Without the help list, each unknown field is probed once and the verdict cached."""
    req = [f for f in fields if _PL_NV_FIELD_RE.match(f)]
    if _PL_FAKE:
        return req
    sup = nvsmi_supported_fields()
    if sup is not None:
        return [f for f in req if f in sup]
    path = nvsmi_path()
    if not path:
        return []
    good = []
    for f in req:
        with _PL_NV_LOCK:
            if f in _PL_NV["good"]:
                good.append(f)
                continue
            if f in _PL_NV["bad"]:
                continue
        rc, out, _err = run([path, "--query-gpu=" + f, "--format=csv,noheader,nounits"], timeout=10, quiet=True)
        ok = rc == 0 and out.strip() and "not a valid field" not in out.lower()
        with _PL_NV_LOCK:
            (_PL_NV["good"] if ok else _PL_NV["bad"]).add(f)
        if ok:
            good.append(f)
    return good


def nv_decode_reasons(mask):
    """clocks_event_reasons.active (hex string or int) -> ['sw_power_cap', ...]. Unknown bits are ignored."""
    if mask is None:
        return []
    try:
        v = int(mask, 16) if isinstance(mask, str) else int(mask)
    except (TypeError, ValueError):
        return []
    return [n for b, n in sorted(NVSMI_REASON_BITS.items()) if v & b]


_PL_T0 = time.time()


def _pl_demo_nv_row(fields):
    """Live-looking values of his RTX 4060 Laptop GPU (idle-ish with load waves)."""
    t = time.time() - _PL_T0
    load = abs(math.sin(t / 4.0))
    util = round(5 + 88 * load)
    busy = util > 20
    vals = {
        "index": 0, "name": "NVIDIA GeForce RTX 4060 Laptop GPU", "driver_version": "592.82",
        "pci.bus_id": "00000000:01:00.0", "uuid": "GPU-demo-4060", "vbios_version": None,
        "temperature.gpu": round(49 + 18 * abs(math.sin(t / 9.0))), "utilization.gpu": util,
        "utilization.memory": round(util * 0.4), "clocks.gr": round(2505 + 15 * math.sin(t)) if busy else 210,
        "clocks.current.graphics": round(2505 + 15 * math.sin(t)) if busy else 210,
        "clocks.mem": 8001 if busy else 405, "clocks.current.memory": 8001 if busy else 405,
        "clocks.max.graphics": 3105, "clocks.max.gr": 3105, "clocks.max.memory": 8001, "clocks.max.mem": 8001,
        "power.draw": round(1.7 + 53.5 * load, 2), "power.draw.average": round(1.7 + 52.0 * load, 2),
        "power.draw.instant": round(1.7 + 55.0 * load, 2), "power.limit": None, "enforced.power.limit": 80.0,
        "power.default_limit": 80.0, "power.min_limit": 5.0, "power.max_limit": 120.0,
        "memory.total": 8188, "memory.used": round(146 + 2400 * load), "memory.free": round(8042 - 2400 * load),
        "pstate": "P0" if busy else "P8", "pcie.link.gen.current": 4 if busy else 1, "pcie.link.gen.max": 4,
        "pcie.link.gen.gpucurrent": 4 if busy else 1, "pcie.link.width.current": 8, "pcie.link.width.max": 8,
        "clocks_event_reasons.active": "0x0000000000000000" if busy else "0x0000000000000001",
        "clocks_throttle_reasons.active": "0x0000000000000000" if busy else "0x0000000000000001",
        "fan.speed": None, "display_active": "Enabled", "display_mode": "Enabled",
    }
    return dict((f, vals.get(f)) for f in fields)


def nvsmi_query(fields):
    """One nvidia-smi query: [ {field: value-or-None} per GPU ]. Fields the driver does not know come back None
    (instead of failing the whole query). [] when there is no NVIDIA GPU / nvidia-smi."""
    req = [str(f).strip() for f in (fields or []) if _PL_NV_FIELD_RE.match(str(f).strip())]
    if not req:
        return []
    if _PL_FAKE:
        return [_pl_demo_nv_row(req)]
    path = nvsmi_path()
    if not path:
        return []
    good = nvsmi_filter_fields(req)
    if not good:
        return []
    rc, out, err = run([path, "--query-gpu=" + ",".join(good), "--format=csv,noheader,nounits"], timeout=10,
                       quiet=True)
    if rc != 0:
        log("nvidia-smi query rc=%s: %s" % (rc, (err or out).strip()[:200]), level="warn")
        return []
    rows = nvsmi_parse_csv(out, good)
    return [dict((f, r.get(f)) for f in req) for r in rows]


def _pl_nv_bar1_mb():
    if _PL_FAKE:
        return 8192
    path = nvsmi_path()
    if not path:
        return None
    rc, out, _err = run([path, "-q", "-d", "MEMORY"], timeout=10, quiet=True)
    m = re.search(r"BAR1 Memory Usage\s*[\r\n]+\s*Total\s*:\s*(\d+)\s*MiB", out or "")
    return int(m.group(1)) if (rc == 0 and m) else None


_PL_GPU_STATIC = ["name", "driver_version", "memory.total", "power.default_limit", "power.min_limit",
                  "power.max_limit", "power.limit", "enforced.power.limit", "pcie.link.gen.current",
                  "pcie.link.gen.max", "pcie.link.width.current", "pcie.link.width.max", "clocks.max.graphics",
                  "clocks.max.memory", "vbios_version", "pstate", "temperature.gpu", "pci.bus_id"]


def gpu_info(force=False):
    """Static facts of the NVIDIA GPU (cached 30 s). power_limit_w is None on GeForce laptops ([N/A]: the OEM
    firmware and Dynamic Boost own it); enforced_power_w is what the driver applies right now."""
    with _PL_NV_LOCK:
        if not force and _PL_NV["info"] is not None and time.time() - _PL_NV["info_t"] < 30:
            return dict(_PL_NV["info"])
    keys = ("name", "driver", "vram_mb", "power_default_w", "power_min_w", "power_max_w", "power_limit_w",
            "enforced_power_w", "pcie_gen_cur", "pcie_gen_max", "pcie_width_cur", "pcie_width_max", "bar1_mb",
            "rebar", "max_clock_mhz", "max_mem_clock_mhz", "vbios", "pstate", "temp_c", "bus_id")
    info = dict((k, None) for k in keys)
    info["ok"] = False
    rows = nvsmi_query(_PL_GPU_STATIC)
    if not rows:
        info["reason"] = L("No NVIDIA GPU or nvidia-smi not found.",
                           "Nenhuma GPU NVIDIA ou o nvidia-smi não foi encontrado.")
    else:
        r = rows[0]
        bar1 = _pl_nv_bar1_mb()
        info.update(ok=True, name=r.get("name"), driver=r.get("driver_version"), vram_mb=r.get("memory.total"),
                    power_default_w=r.get("power.default_limit"), power_min_w=r.get("power.min_limit"),
                    power_max_w=r.get("power.max_limit"), power_limit_w=r.get("power.limit"),
                    enforced_power_w=r.get("enforced.power.limit"), pcie_gen_cur=r.get("pcie.link.gen.current"),
                    pcie_gen_max=r.get("pcie.link.gen.max"), pcie_width_cur=r.get("pcie.link.width.current"),
                    pcie_width_max=r.get("pcie.link.width.max"), bar1_mb=bar1,
                    rebar=(bar1 > 256) if isinstance(bar1, int) else None,
                    max_clock_mhz=r.get("clocks.max.graphics"), max_mem_clock_mhz=r.get("clocks.max.memory"),
                    vbios=r.get("vbios_version"), pstate=r.get("pstate"), temp_c=r.get("temperature.gpu"),
                    bus_id=r.get("pci.bus_id"), gpu_count=len(rows))
    with _PL_NV_LOCK:
        _PL_NV["info"] = dict(info)
        _PL_NV["info_t"] = time.time()
    return info


def nv_driver_from_windows(ver):
    """Windows driver version of an NVIDIA adapter -> NVIDIA version: '32.0.15.9282' -> '592.82'."""
    parts = str(ver or "").split(".")
    if len(parts) < 4 or not all(p.isdigit() for p in parts[-2:]):
        return None
    digits = (parts[-2] + parts[-1].zfill(4))[-5:]
    return "%s.%s" % (digits[:3], digits[3:])


# ---------------------------------------------------------------------------
# Displays: EnumDisplayDevices/Settings (modes) + QueryDisplayConfig (connector, EDID name, adapter, HDR)
# ---------------------------------------------------------------------------

class W_DEVMODEW(ctypes.Structure):  # display variant of the unions; 220 bytes
    _fields_ = [("dmDeviceName", W_WCHAR * 32), ("dmSpecVersion", W_WORD), ("dmDriverVersion", W_WORD),
                ("dmSize", W_WORD), ("dmDriverExtra", W_WORD), ("dmFields", W_DWORD),
                ("dmPositionX", W_LONG), ("dmPositionY", W_LONG), ("dmDisplayOrientation", W_DWORD),
                ("dmDisplayFixedOutput", W_DWORD), ("dmColor", ctypes.c_int16), ("dmDuplex", ctypes.c_int16),
                ("dmYResolution", ctypes.c_int16), ("dmTTOption", ctypes.c_int16), ("dmCollate", ctypes.c_int16),
                ("dmFormName", W_WCHAR * 32), ("dmLogPixels", W_WORD), ("dmBitsPerPel", W_DWORD),
                ("dmPelsWidth", W_DWORD), ("dmPelsHeight", W_DWORD), ("dmDisplayFlags", W_DWORD),
                ("dmDisplayFrequency", W_DWORD), ("dmICMMethod", W_DWORD), ("dmICMIntent", W_DWORD),
                ("dmMediaType", W_DWORD), ("dmDitherType", W_DWORD), ("dmReserved1", W_DWORD),
                ("dmReserved2", W_DWORD), ("dmPanningWidth", W_DWORD), ("dmPanningHeight", W_DWORD)]


class W_DISPLAY_DEVICEW(ctypes.Structure):  # 840 bytes
    _fields_ = [("cb", W_DWORD), ("DeviceName", W_WCHAR * 32), ("DeviceString", W_WCHAR * 128),
                ("StateFlags", W_DWORD), ("DeviceID", W_WCHAR * 128), ("DeviceKey", W_WCHAR * 128)]


class W_LUID(ctypes.Structure):
    _fields_ = [("LowPart", W_DWORD), ("HighPart", W_LONG)]


class W_RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", W_DWORD), ("Denominator", W_DWORD)]


class W_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", W_LUID), ("id", W_DWORD), ("modeInfoIdx", W_DWORD), ("statusFlags", W_DWORD)]


class W_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [("adapterId", W_LUID), ("id", W_DWORD), ("modeInfoIdx", W_DWORD), ("outputTechnology", W_DWORD),
                ("rotation", W_DWORD), ("scaling", W_DWORD), ("refreshRate", W_RATIONAL),
                ("scanLineOrdering", W_DWORD), ("targetAvailable", W_BOOL), ("statusFlags", W_DWORD)]


class W_PATH_INFO(ctypes.Structure):  # 72 bytes
    _fields_ = [("sourceInfo", W_PATH_SOURCE_INFO), ("targetInfo", W_PATH_TARGET_INFO), ("flags", W_DWORD)]


class W_REGION(ctypes.Structure):
    _fields_ = [("cx", W_DWORD), ("cy", W_DWORD)]


class W_VIDEO_SIGNAL_INFO(ctypes.Structure):
    _fields_ = [("pixelRate", W_QWORD), ("hSyncFreq", W_RATIONAL), ("vSyncFreq", W_RATIONAL),
                ("activeSize", W_REGION), ("totalSize", W_REGION), ("videoStandard", W_DWORD),
                ("scanLineOrdering", W_DWORD)]


class W_MODE_UNION(ctypes.Union):
    _fields_ = [("targetVideoSignalInfo", W_VIDEO_SIGNAL_INFO), ("raw", W_BYTE * 48)]


class W_MODE_INFO(ctypes.Structure):  # 64 bytes
    _fields_ = [("infoType", W_DWORD), ("id", W_DWORD), ("adapterId", W_LUID), ("u", W_MODE_UNION)]


class W_DEVINFO_HEADER(ctypes.Structure):  # 20 bytes
    _fields_ = [("type", W_DWORD), ("size", W_DWORD), ("adapterId", W_LUID), ("id", W_DWORD)]


class W_TARGET_DEVICE_NAME(ctypes.Structure):  # 420 bytes
    _fields_ = [("header", W_DEVINFO_HEADER), ("flags", W_DWORD), ("outputTechnology", W_DWORD),
                ("edidManufactureId", W_WORD), ("edidProductCodeId", W_WORD), ("connectorInstance", W_DWORD),
                ("monitorFriendlyDeviceName", W_WCHAR * 64), ("monitorDevicePath", W_WCHAR * 128)]


class W_SOURCE_DEVICE_NAME(ctypes.Structure):  # 84 bytes
    _fields_ = [("header", W_DEVINFO_HEADER), ("viewGdiDeviceName", W_WCHAR * 32)]


class W_ADAPTER_NAME(ctypes.Structure):  # 276 bytes
    _fields_ = [("header", W_DEVINFO_HEADER), ("adapterDevicePath", W_WCHAR * 128)]


class W_ADV_COLOR_INFO(ctypes.Structure):  # 32 bytes, DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO (type 9)
    _fields_ = [("header", W_DEVINFO_HEADER), ("value", W_DWORD), ("colorEncoding", W_DWORD),
                ("bitsPerColorChannel", W_DWORD)]


DISPLAY_OUTPUT_TECH = {0xFFFFFFFF: "other", 0: "VGA", 1: "S-Video", 2: "composite", 3: "component", 4: "DVI",
                       5: "HDMI", 6: "internal (LVDS)", 8: "D-JPN", 9: "SDI", 10: "DisplayPort",
                       11: "internal (eDP)", 12: "UDI", 13: "internal (UDI)", 14: "SDTV dongle", 15: "Miracast",
                       16: "indirect (wired)", 17: "virtual", 18: "DisplayPort over USB-C",
                       0x80000000: "internal"}
_PL_INTERNAL_TECH = {6, 11, 13, 0x80000000}
_PL_GPU_VENDOR = {"10DE": "NVIDIA", "8086": "Intel", "1002": "AMD", "1414": "Microsoft"}

_PL_DEMO_DISPLAYS = [  # his laptop (v2 scan 2026-09-30); connector types are a demo guess
    {"device": "\\\\.\\DISPLAY1", "name": "Generic PnP Monitor", "edid_name": None, "adapter": "Intel(R) UHD Graphics",
     "adapter_vendor": "Intel", "output_tech": "internal (eDP)", "output_tech_code": 11, "internal": True,
     "width": 1920, "height": 1080, "hz": 165, "hz_exact": 165.0, "max_hz": 165, "rates": [60, 165],
     "primary": False, "hdr_supported": False, "hdr_on": False, "bpc": 8},
    {"device": "\\\\.\\DISPLAY2", "name": "Generic PnP Monitor", "edid_name": None, "adapter": "Intel(R) UHD Graphics",
     "adapter_vendor": "Intel", "output_tech": "DisplayPort", "output_tech_code": 10, "internal": False,
     "width": 1920, "height": 1080, "hz": 200, "hz_exact": 200.0, "max_hz": 200,
     "rates": [48, 59, 60, 75, 100, 120, 144, 165, 200], "primary": True, "hdr_supported": False, "hdr_on": False,
     "bpc": 8},
    {"device": "\\\\.\\DISPLAY5", "name": "Generic PnP Monitor", "edid_name": None,
     "adapter": "NVIDIA GeForce RTX 4060 Laptop GPU", "adapter_vendor": "NVIDIA", "output_tech": "HDMI",
     "output_tech_code": 5, "internal": False, "width": 1920, "height": 1080, "hz": 59, "hz_exact": 59.94,
     "max_hz": 60, "rates": [59, 60], "primary": False, "hdr_supported": False, "hdr_on": False, "bpc": 8},
]


def _pl_enum_displays():
    enum_dd = _pl_fn("user32", "EnumDisplayDevicesW", W_BOOL, [ctypes.c_wchar_p, W_DWORD, ctypes.c_void_p, W_DWORD])
    enum_ds = _pl_fn("user32", "EnumDisplaySettingsW", W_BOOL, [ctypes.c_wchar_p, W_DWORD, ctypes.c_void_p])
    out = []
    for i in range(32):
        dd = W_DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)
        if not enum_dd(None, i, ctypes.byref(dd), 0):
            break
        if not dd.StateFlags & 0x1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        dev = w_str(dd.DeviceName)
        cur = W_DEVMODEW()
        cur.dmSize = ctypes.sizeof(cur)
        if not enum_ds(dev, 0xFFFFFFFF, ctypes.byref(cur)):  # ENUM_CURRENT_SETTINGS
            continue
        rates = set()
        j = 0
        while j < 6000:
            m = W_DEVMODEW()
            m.dmSize = ctypes.sizeof(m)
            if not enum_ds(dev, j, ctypes.byref(m)):
                break
            j += 1
            if (m.dmPelsWidth, m.dmPelsHeight) != (cur.dmPelsWidth, cur.dmPelsHeight):
                continue
            if m.dmBitsPerPel != cur.dmBitsPerPel or (m.dmDisplayFlags & 0x2) or m.dmDisplayFrequency <= 1:
                continue  # other bit depth, interlaced, or "hardware default"
            rates.add(int(m.dmDisplayFrequency))
        hz = int(cur.dmDisplayFrequency)
        if hz > 1:
            rates.add(hz)
        mon = W_DISPLAY_DEVICEW()
        mon.cb = ctypes.sizeof(mon)
        name = None
        if enum_dd(dev, 0, ctypes.byref(mon), 0):
            name = w_str(mon.DeviceString) or None
        vm = re.search(r"VEN_([0-9A-F]{4})", w_str(dd.DeviceID), re.I)
        out.append({"device": dev, "name": name, "edid_name": None, "adapter": w_str(dd.DeviceString),
                    "adapter_vendor": _PL_GPU_VENDOR.get(vm.group(1).upper(), vm.group(1)) if vm else None,
                    "output_tech": None, "output_tech_code": None, "internal": None,
                    "width": int(cur.dmPelsWidth), "height": int(cur.dmPelsHeight), "hz": hz, "hz_exact": None,
                    "max_hz": max(rates) if rates else hz, "rates": sorted(rates),
                    "primary": bool(dd.StateFlags & 0x4), "hdr_supported": None, "hdr_on": None, "bpc": None})
    return out


def _pl_ccd_paths():
    """{'\\\\.\\displayN' (lower): {edid_name, tech, internal, hz_exact, vendor, hdr...}} from QueryDisplayConfig."""
    sizes = _pl_fn("user32", "GetDisplayConfigBufferSizes", W_LONG, [W_DWORD, ctypes.c_void_p, ctypes.c_void_p])
    query = _pl_fn("user32", "QueryDisplayConfig", W_LONG, [W_DWORD] + [ctypes.c_void_p] * 5)
    info = _pl_fn("user32", "DisplayConfigGetDeviceInfo", W_LONG, [ctypes.c_void_p])
    n_paths, n_modes = W_DWORD(), W_DWORD()
    paths = None
    for _attempt in range(3):  # the topology can change between the two calls
        if sizes(0x2, ctypes.byref(n_paths), ctypes.byref(n_modes)):  # QDC_ONLY_ACTIVE_PATHS
            return {}
        paths = (W_PATH_INFO * max(1, n_paths.value))()
        modes = (W_MODE_INFO * max(1, n_modes.value))()
        rc = query(0x2, ctypes.byref(n_paths), paths, ctypes.byref(n_modes), modes, None)
        if rc == 0:
            break
        if rc != 122:  # ERROR_INSUFFICIENT_BUFFER
            return {}
    else:
        return {}
    out = {}
    for k in range(n_paths.value):
        p = paths[k]
        src = W_SOURCE_DEVICE_NAME()
        src.header.type, src.header.size = 1, ctypes.sizeof(src)
        src.header.adapterId, src.header.id = p.sourceInfo.adapterId, p.sourceInfo.id
        tgt = W_TARGET_DEVICE_NAME()
        tgt.header.type, tgt.header.size = 2, ctypes.sizeof(tgt)
        tgt.header.adapterId, tgt.header.id = p.targetInfo.adapterId, p.targetInfo.id
        ada = W_ADAPTER_NAME()
        ada.header.type, ada.header.size = 4, ctypes.sizeof(ada)
        ada.header.adapterId = p.targetInfo.adapterId
        col = W_ADV_COLOR_INFO()
        col.header.type, col.header.size = 9, ctypes.sizeof(col)
        col.header.adapterId, col.header.id = p.targetInfo.adapterId, p.targetInfo.id
        if info(ctypes.byref(src)) != 0:
            continue
        gdi = w_str(src.viewGdiDeviceName)
        friendly = w_str(tgt.monitorFriendlyDeviceName) if info(ctypes.byref(tgt)) == 0 else ""
        vendor = None
        if info(ctypes.byref(ada)) == 0:
            vm = re.search(r"VEN_([0-9A-F]{4})", w_str(ada.adapterDevicePath), re.I)
            vendor = _PL_GPU_VENDOR.get(vm.group(1).upper(), vm.group(1)) if vm else None
        hdr = None
        if info(ctypes.byref(col)) == 0:
            hdr = {"supported": bool(col.value & 1), "on": bool(col.value & 2),
                   "bpc": int(col.bitsPerColorChannel) or None}
        tech = int(p.targetInfo.outputTechnology)
        rr = p.targetInfo.refreshRate
        if gdi.lower() not in out:
            out[gdi.lower()] = {"edid_name": friendly or None, "tech_code": tech,
                                "tech": DISPLAY_OUTPUT_TECH.get(tech, str(tech)), "internal": tech in _PL_INTERNAL_TECH,
                                "hz_exact": round(rr.Numerator / float(rr.Denominator), 3) if rr.Denominator else None,
                                "vendor": vendor, "hdr": hdr}
    return out


def display_paths():
    """Every active screen: [{device, name, edid_name, adapter, adapter_vendor, output_tech, output_tech_code,
    internal, width, height, hz, hz_exact, max_hz, rates, primary, hdr_supported, hdr_on, bpc}]."""
    if _PL_FAKE:
        rows = copy.deepcopy(_PL_DEMO_DISPLAYS)
    else:
        rows = []
        try:
            rows = _pl_enum_displays()
        except Exception:
            log_exc("display_paths (modes)")
        try:
            ccd = _pl_ccd_paths()
        except Exception:
            log_exc("display_paths (QueryDisplayConfig)")
            ccd = {}
        for r in rows:
            c = ccd.get(r["device"].lower())
            if not c:
                continue
            r.update(edid_name=c["edid_name"], output_tech=c["tech"], output_tech_code=c["tech_code"],
                     internal=c["internal"], hz_exact=c["hz_exact"])
            if c["edid_name"]:
                r["name"] = c["edid_name"]
            if c["vendor"]:
                r["adapter_vendor"] = c["vendor"]
            if c["hdr"]:
                r.update(hdr_supported=c["hdr"]["supported"], hdr_on=c["hdr"]["on"], bpc=c["hdr"]["bpc"])
    if DRY_RUN:
        for r in rows:
            v = plat_sim_get("hz|" + r["device"].lower())
            if v:
                r["hz"] = int(v)
                r["hz_exact"] = float(v)
    return rows


def primary_refresh_hz(displays=None):
    rows = display_paths() if displays is None else displays
    prim = [d for d in rows if d.get("primary")] or rows[:1]
    return prim[0].get("hz") if prim else None


def display_mux_state(displays=None):
    """'discrete' (internal panel on the NVIDIA GPU), 'hybrid' (internal panel on the iGPU) or 'unknown'."""
    rows = display_paths() if displays is None else displays
    internal = [d for d in rows if d.get("internal")]
    if not internal:
        return "unknown"
    return "discrete" if internal[0].get("adapter_vendor") in ("NVIDIA", "AMD") and \
        "Radeon(TM) Graphics" not in (internal[0].get("adapter") or "") else "hybrid"


def _pl_disp_label(d, pt=False):
    num = re.search(r"DISPLAY(\d+)", d.get("device") or "")
    tag = (("tela %s" if pt else "screen %s") % num.group(1)) if num else (d.get("device") or "?")
    return d.get("edid_name") or tag


def routing_advice(displays=None, dgpu_name=None):
    """Plain-language advice about which GPU drives each screen. [] when nothing to say.
    Items: {code, severity, device, hz, estimate, text: L}. Gains are estimates until measured with A/B."""
    rows = display_paths() if displays is None else displays
    if not rows:
        return []
    gpu = dgpu_name or "NVIDIA"
    igpu = ("Intel",)
    fast = max(rows, key=lambda d: (d.get("max_hz") or 0, bool(d.get("primary"))))
    adv = []
    on_dgpu_ext = [d for d in rows if d.get("adapter_vendor") == "NVIDIA" and not d.get("internal")]
    internal = [d for d in rows if d.get("internal")]
    if fast.get("adapter_vendor") in igpu:
        hz = fast.get("max_hz") or fast.get("hz")
        if fast.get("internal"):
            adv.append({"code": "internal_hybrid", "severity": "warn", "device": fast["device"], "hz": hz,
                        "estimate": True, "text": L(
                            "The laptop screen (%d Hz) is drawn by the Intel graphics chip (hybrid mode). Games still "
                            "render on the %s, but every frame is copied through the Intel chip, which costs some FPS "
                            "and adds a little latency. Discrete GPU mode (the MUX switch, in the BIOS or with OmenMon) "
                            "removes that copy." % (hz, gpu),
                            "A tela do notebook (%d Hz) é desenhada pelo chip gráfico da Intel (modo híbrido). Os jogos "
                            "continuam rodando na %s, mas cada quadro passa pelo chip da Intel, o que custa um pouco de "
                            "FPS e acrescenta um pouco de latência. O modo GPU dedicada (chave MUX, na BIOS ou pelo "
                            "OmenMon) elimina essa cópia." % (hz, gpu))})
        elif on_dgpu_ext:
            o = on_dgpu_ext[0]
            ohz = o.get("max_hz") or o.get("hz")
            adv.append({"code": "swap_cables", "severity": "warn", "device": fast["device"], "hz": hz,
                        "other_device": o["device"], "estimate": True, "text": L(
                            "Your %d Hz screen (%s) is plugged into a port wired to the Intel chip, while the %d Hz "
                            "screen (%s) uses a port wired to the %s. Swap the two cables so the fast screen runs "
                            "straight from the %s." % (hz, _pl_disp_label(fast), ohz, _pl_disp_label(o), gpu, gpu),
                            "Sua tela de %d Hz (%s) está ligada numa porta conectada ao chip da Intel, enquanto a tela "
                            "de %d Hz (%s) usa uma porta conectada à %s. Troque os dois cabos de porta para a tela "
                            "rápida ficar direto na %s." % (hz, _pl_disp_label(fast, True), ohz,
                                                            _pl_disp_label(o, True), gpu, gpu))})
        else:
            adv.append({"code": "try_dgpu_port", "severity": "warn", "device": fast["device"], "hz": hz,
                        "estimate": True, "text": L(
                            "Your %d Hz screen (%s) is plugged into a port wired to the Intel chip. On most gaming "
                            "laptops the HDMI port (and sometimes one USB-C port) is wired to the %s. Try another port, "
                            "then run the scan again to confirm." % (hz, _pl_disp_label(fast), gpu),
                            "Sua tela de %d Hz (%s) está ligada numa porta conectada ao chip da Intel. Na maioria dos "
                            "notebooks gamer a porta HDMI (e às vezes uma USB-C) é ligada à %s. Teste outra porta e "
                            "rode a verificação de novo para confirmar." % (hz, _pl_disp_label(fast, True), gpu))})
    if internal and internal[0] is not fast and internal[0].get("adapter_vendor") in igpu:
        d = internal[0]
        adv.append({"code": "internal_hybrid_secondary", "severity": "info", "device": d["device"],
                    "hz": d.get("max_hz") or d.get("hz"), "estimate": True, "text": L(
                        "The laptop screen runs through the Intel chip (hybrid mode). It only matters if you game on "
                        "the laptop screen; Discrete GPU mode (MUX) fixes it.",
                        "A tela do notebook passa pelo chip da Intel (modo híbrido). Só faz diferença se você joga na "
                        "tela do notebook; o modo GPU dedicada (MUX) resolve.")})
    return adv


def display_mode_change(device, hz):
    """Change only the refresh rate of one screen. Refuses rates the screen does not list. Reads the mode back.
    {ok, device, hz, before, after, code, message}. (Auto-revert safety nets belong to the caller.)"""
    res = {"ok": False, "device": device, "hz": hz, "before": None, "after": None, "code": None, "message": ""}
    rows = display_paths()
    row = next((d for d in rows if (d.get("device") or "").lower() == str(device or "").lower()), None)
    if not row:
        res["message"] = "unknown display"
        return res
    try:
        want = int(round(float(hz)))
    except (TypeError, ValueError):
        res["message"] = "bad refresh rate"
        return res
    res["hz"] = want
    res["before"] = row.get("hz")
    if want not in (row.get("rates") or []):
        res["message"] = "rate not offered by this screen"
        return res
    if DRY_RUN:
        plat_sim_set("hz|" + row["device"].lower(), want)
        res.update(ok=True, after=want, message="simulated")
        return res
    try:
        enum_ds = _pl_fn("user32", "EnumDisplaySettingsW", W_BOOL, [ctypes.c_wchar_p, W_DWORD, ctypes.c_void_p])
        change = _pl_fn("user32", "ChangeDisplaySettingsExW", W_LONG,
                        [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, W_DWORD, ctypes.c_void_p])
        dm = W_DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not enum_ds(row["device"], 0xFFFFFFFF, ctypes.byref(dm)):
            res["message"] = "EnumDisplaySettings failed"
            return res
        dm.dmDisplayFrequency = want
        dm.dmFields = 0x00400000 | 0x00080000 | 0x00100000  # DISPLAYFREQUENCY | PELSWIDTH | PELSHEIGHT
        rc = change(row["device"], ctypes.byref(dm), None, 0x2, None)  # CDS_TEST
        if rc != 0:
            res.update(code=rc, message="mode rejected by the driver (%d)" % rc)
            return res
        rc = change(row["device"], ctypes.byref(dm), None, 0x1, None)  # CDS_UPDATEREGISTRY
        res["code"] = rc
        cur = W_DEVMODEW()
        cur.dmSize = ctypes.sizeof(cur)
        if enum_ds(row["device"], 0xFFFFFFFF, ctypes.byref(cur)):
            res["after"] = int(cur.dmDisplayFrequency)
        res["ok"] = rc == 0 and res["after"] == want
        res["message"] = {0: "ok", 1: "Windows needs a restart to apply this mode", -1: "driver failed",
                          -2: "mode not supported", -3: "could not save to the registry"}.get(rc, "rc %s" % rc)
    except Exception as e:
        log_exc("display_mode_change")
        res["message"] = str(e)
    return res


def display_set_hz(device, hz):
    r = display_mode_change(device, hz)
    if not r["ok"]:
        log("display_set_hz %s %s: %s" % (device, hz, r["message"]), level="warn")
    return bool(r["ok"])


# ---------------------------------------------------------------------------
# Timer resolution (query + checked request with the Windows 11 throttling opt-out) and mouse
# ---------------------------------------------------------------------------

_PL_TIMER = {"active": False, "cur_100ns": None, "status": None}


def timer_resolution_query():
    """{min_ms, max_ms, cur_ms} from NtQueryTimerResolution. NT naming: min = coarsest (15.625), max = finest (0.5).
    coarsest_ms / finest_ms are given too so nobody has to remember that."""
    if _PL_FAKE:
        cur = 0.5 if _PL_TIMER["active"] else 15.625
        return {"min_ms": 15.625, "max_ms": 0.5, "cur_ms": cur, "coarsest_ms": 15.625, "finest_ms": 0.5}
    try:
        mn, mx, cur = W_DWORD(), W_DWORD(), W_DWORD()
        st = _pl_fn("ntdll", "NtQueryTimerResolution", ctypes.c_int32, [ctypes.c_void_p] * 3)(
            ctypes.byref(mn), ctypes.byref(mx), ctypes.byref(cur)) & 0xFFFFFFFF
        if st != 0:
            log("NtQueryTimerResolution status 0x%08X" % st, level="warn")
            return {"min_ms": None, "max_ms": None, "cur_ms": None, "coarsest_ms": None, "finest_ms": None}
        return {"min_ms": mn.value / 10000.0, "max_ms": mx.value / 10000.0, "cur_ms": cur.value / 10000.0,
                "coarsest_ms": mn.value / 10000.0, "finest_ms": mx.value / 10000.0}
    except Exception:
        log_exc("timer_resolution_query")
        return {"min_ms": None, "max_ms": None, "cur_ms": None, "coarsest_ms": None, "finest_ms": None}


class W_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [("Version", W_DWORD), ("ControlMask", W_DWORD), ("StateMask", W_DWORD)]


def timer_resolution_request(on, desired_ms=0.5):
    """Request (or release) a finer timer for THIS process. Since Windows 10 2004 it reaches other processes only
    with GlobalTimerResolutionRequests=1. NTSTATUS checked; never claims success otherwise.
    {ok, status, cur_ms, scope}."""
    res = {"ok": False, "status": None, "cur_ms": None, "scope": "process"}
    if DRY_RUN:
        _PL_TIMER["active"] = bool(on)
        res.update(ok=True, status=0, cur_ms=desired_ms if on else 15.625, scope="simulated")
        return res
    try:
        k32 = "kernel32"
        if on:
            cur_proc = _pl_fn(k32, "GetCurrentProcess", ctypes.c_void_p, [])()
            s = W_POWER_THROTTLING_STATE(1, 0x4, 0)  # IGNORE_TIMER_RESOLUTION controlled, state off
            _pl_fn(k32, "SetProcessInformation", W_BOOL, [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, W_DWORD])(
                cur_proc, 4, ctypes.byref(s), ctypes.sizeof(s))  # ProcessPowerThrottling
        q = timer_resolution_query()
        want = int(round(float(desired_ms) * 10000))
        if q.get("finest_ms"):
            want = max(want, int(round(q["finest_ms"] * 10000)))
        cur = W_DWORD()
        st = _pl_fn("ntdll", "NtSetTimerResolution", ctypes.c_int32, [W_DWORD, W_BYTE, ctypes.c_void_p])(
            want, 1 if on else 0, ctypes.byref(cur)) & 0xFFFFFFFF
        res["status"] = st
        if st == 0 or (not on and st == 0xC0000245):  # STATUS_TIMER_RESOLUTION_NOT_SET: nothing to release
            _PL_TIMER.update(active=bool(on), cur_100ns=cur.value, status=st)
            res.update(ok=True, cur_ms=cur.value / 10000.0 if cur.value else None)
        else:
            log("NtSetTimerResolution status 0x%08X" % st, level="warn")
    except Exception:
        log_exc("timer_resolution_request")
    ok, v, _t = reg_read("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel",
                         "GlobalTimerResolutionRequests")
    if ok and v == 1 and res["scope"] == "process":
        res["scope"] = "global"
    return res


def _pl_spi_mouse_get():
    arr = (ctypes.c_int32 * 3)()
    ok = _pl_fn("user32", "SystemParametersInfoW", W_BOOL, [W_DWORD, W_DWORD, ctypes.c_void_p, W_DWORD])(
        0x0003, 0, arr, 0)  # SPI_GETMOUSE
    return [int(arr[0]), int(arr[1]), int(arr[2])] if ok else None


def mouse_epp_get():
    """Enhance Pointer Precision: True on, False off, None unknown. (Raw-input games like CS2 ignore it.)"""
    if DRY_RUN:
        v = plat_sim_get("mouse|epp")
        if v is not None:
            return bool(v)
    if _PL_FAKE:
        return True
    try:
        cur = _pl_spi_mouse_get()
        return None if cur is None else cur[2] != 0
    except Exception:
        log_exc("mouse_epp_get")
        return None


def mouse_epp_set(on):
    """Live (SPI_SETMOUSE) + persisted to HKCU\\Control Panel\\Mouse, keeping the thresholds like the Settings
    toggle does. Read back."""
    if DRY_RUN:
        plat_sim_set("mouse|epp", bool(on))
        return True
    try:
        cur = _pl_spi_mouse_get() or [6, 10, 1]
        t1, t2 = (cur[0], cur[1]) if (cur[0] or cur[1]) else (6, 10)
        arr = (ctypes.c_int32 * 3)(t1, t2, 1 if on else 0)
        ok = _pl_fn("user32", "SystemParametersInfoW", W_BOOL, [W_DWORD, W_DWORD, ctypes.c_void_p, W_DWORD])(
            0x0004, 0, arr, 0x01 | 0x02)  # SPI_SETMOUSE, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
        if not ok:
            log("SPI_SETMOUSE failed %s" % _pl_lasterr(), level="warn")
            return False
    except Exception:
        log_exc("mouse_epp_set")
        return False
    return mouse_epp_get() == bool(on)


# ---------------------------------------------------------------------------
# Processes (psutil when present, else Toolhelp32 + GetProcessTimes; protected list for kill)
# ---------------------------------------------------------------------------

class W_PROCESSENTRY32W(ctypes.Structure):  # 568 bytes on x64
    _fields_ = [("dwSize", W_DWORD), ("cntUsage", W_DWORD), ("th32ProcessID", W_DWORD),
                ("th32DefaultHeapID", W_SIZE), ("th32ModuleID", W_DWORD), ("cntThreads", W_DWORD),
                ("th32ParentProcessID", W_DWORD), ("pcPriClassBase", W_LONG), ("dwFlags", W_DWORD),
                ("szExeFile", W_WCHAR * 260)]


class W_PROCESS_MEMORY_COUNTERS(ctypes.Structure):  # 72 bytes on x64
    _fields_ = [("cb", W_DWORD), ("PageFaultCount", W_DWORD), ("PeakWorkingSetSize", W_SIZE),
                ("WorkingSetSize", W_SIZE), ("QuotaPeakPagedPoolUsage", W_SIZE), ("QuotaPagedPoolUsage", W_SIZE),
                ("QuotaPeakNonPagedPoolUsage", W_SIZE), ("QuotaNonPagedPoolUsage", W_SIZE),
                ("PagefileUsage", W_SIZE), ("PeakPagefileUsage", W_SIZE)]


PROCESS_PROTECTED = {"system", "system idle process", "idle", "registry", "secure system", "memcompression",
                     "memory compression", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
                     "lsass.exe", "lsaiso.exe", "svchost.exe", "fontdrvhost.exe", "dwm.exe", "msmpeng.exe",
                     "nissrv.exe", "mpdefendercoreservice.exe", "securityhealthservice.exe", "sgrmbroker.exe",
                     "audiodg.exe", "spoolsv.exe", "explorer.exe", "taskmgr.exe", "conhost.exe", "sihost.exe",
                     "ctfmon.exe", "vmmem", "vmmemwsl", "wudfhost.exe", "dllhost.exe", "runtimebroker.exe",
                     "searchindexer.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe"}

_PL_DEMO_PROCS = [  # his idle sample (v2 scan 2026-09-30): name, pid, cpu % of the whole machine, MB
    ("OneDrive.exe", 16592, 5.6, 771), ("OfficeClickToRun.exe", 35416, 5.6, 96), ("svchost.exe", 6328, 5.5, 64),
    ("OneDrive.Sync.Service.exe", 4284, 3.4, 850), ("IntelGraphicsSoftware.exe", 19544, 0.6, 42),
    ("MsMpEng.exe", 6756, 0.4, 461), ("esrv_svc.exe", 22804, 0.4, 88), ("steam.exe", 14220, 0.3, 310),
    ("dwm.exe", 1520, 0.2, 552), ("lghub_agent.exe", 9120, 0.2, 180), ("MemCompression", 3884, 0.0, 924),
    ("vmmem", 8136, 0.0, 772), ("msedge.exe", 27824, 0.0, 765), ("Discord.exe", 10896, 0.0, 737),
    ("explorer.exe", 29440, 0.0, 704)]


def _pl_ft_epoch(ft100ns):
    return (int(ft100ns) - 116444736000000000) / 1e7 if ft100ns else None


def _pl_toolhelp():
    """[(pid, ppid, name, threads)] via CreateToolhelp32Snapshot."""
    k = "kernel32"
    snap = _pl_fn(k, "CreateToolhelp32Snapshot", ctypes.c_void_p, [W_DWORD, W_DWORD])(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    out = []
    try:
        first = _pl_fn(k, "Process32FirstW", W_BOOL, [ctypes.c_void_p, ctypes.c_void_p])
        nxt = _pl_fn(k, "Process32NextW", W_BOOL, [ctypes.c_void_p, ctypes.c_void_p])
        e = W_PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = first(snap, ctypes.byref(e))
        while ok:
            out.append((int(e.th32ProcessID), int(e.th32ParentProcessID), w_str(e.szExeFile), int(e.cntThreads)))
            e.dwSize = ctypes.sizeof(e)
            ok = nxt(snap, ctypes.byref(e))
    finally:
        _pl_close(snap)
    return out


def _pl_proc_open_info(pid):
    """(cpu_100ns, create_epoch, mem_mb, exe, session) for one pid; Nones when access is denied."""
    k = "kernel32"
    sess = W_DWORD(0)
    session = None
    try:
        if _pl_fn(k, "ProcessIdToSessionId", W_BOOL, [W_DWORD, ctypes.c_void_p])(pid, ctypes.byref(sess)):
            session = int(sess.value)
    except Exception:
        pass
    h = _pl_fn(k, "OpenProcess", ctypes.c_void_p, [W_DWORD, W_BOOL, W_DWORD])(0x1000, 0, pid)  # QUERY_LIMITED
    if not h:
        return None, None, None, None, session
    try:
        c, x, kt, ut = W_QWORD(), W_QWORD(), W_QWORD(), W_QWORD()
        cpu, created = None, None
        if _pl_fn(k, "GetProcessTimes", W_BOOL, [ctypes.c_void_p] * 5)(
                h, ctypes.byref(c), ctypes.byref(x), ctypes.byref(kt), ctypes.byref(ut)):
            cpu, created = int(kt.value + ut.value), _pl_ft_epoch(c.value)
        mem = None
        pmc = W_PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if _pl_fn(k, "K32GetProcessMemoryInfo", W_BOOL, [ctypes.c_void_p, ctypes.c_void_p, W_DWORD])(
                h, ctypes.byref(pmc), ctypes.sizeof(pmc)):
            mem = round(pmc.WorkingSetSize / 1048576.0, 1)
        exe = None
        buf = ctypes.create_unicode_buffer(1024)
        size = W_DWORD(1024)
        if _pl_fn(k, "QueryFullProcessImageNameW", W_BOOL, [ctypes.c_void_p, W_DWORD, ctypes.c_wchar_p,
                                                             ctypes.c_void_p])(h, 0, buf, ctypes.byref(size)):
            exe = buf.value
        return cpu, created, mem, exe, session
    finally:
        _pl_close(h)


def process_list(sample_s=0.5):
    """[{pid, ppid, name, exe, cpu_pct (share of the whole CPU), mem_mb (working set), create_time, session,
    threads, protected}] sorted by CPU then memory. Blocks about sample_s seconds to measure CPU."""
    me = os.getpid()
    out = []
    if _PL_FAKE:
        killed = set(plat_sim_get("proc|killed", []) or [])
        t = time.time() - _PL_T0
        for i, (n, pid, cpu, mem) in enumerate(_PL_DEMO_PROCS):
            if pid in killed:
                continue
            out.append({"pid": pid, "ppid": 1000, "name": n, "exe": None,
                        "cpu_pct": round(max(0.0, cpu * (0.8 + 0.4 * abs(math.sin(t / 5.0 + i)))), 1),
                        "mem_mb": float(mem), "create_time": _PL_T0 - 3600 - i * 60, "session": 1, "threads": 12,
                        "protected": n.lower() in PROCESS_PROTECTED})
    elif HAVE_PSUTIL:
        ncpu = psutil.cpu_count() or 1
        procs = []
        for p in psutil.process_iter(["pid", "ppid", "name", "exe", "memory_info", "create_time", "num_threads"]):
            try:
                p.cpu_percent(None)
                procs.append(p)
            except Exception:
                pass
        time.sleep(max(0.1, float(sample_s)))
        for p in procs:
            try:
                info = p.info
                if info.get("pid") in (0, me):
                    continue
                mi = info.get("memory_info")
                name = info.get("name") or ""
                out.append({"pid": info["pid"], "ppid": info.get("ppid"), "name": name, "exe": info.get("exe"),
                            "cpu_pct": round(p.cpu_percent(None) / ncpu, 1),
                            "mem_mb": round(mi.rss / 1048576.0, 1) if mi else None,
                            "create_time": info.get("create_time"), "session": None,
                            "threads": info.get("num_threads"), "protected": name.lower() in PROCESS_PROTECTED})
            except Exception:
                continue
    elif IS_WIN:
        try:
            ncpu = os.cpu_count() or 1
            first = {}
            for pid, _pp, _n, _th in _pl_toolhelp():
                if pid:
                    first[pid] = _pl_proc_open_info(pid)[0]
            t0 = time.time()
            time.sleep(max(0.1, float(sample_s)))
            wall = max(1e-3, time.time() - t0)
            for pid, ppid, name, threads in _pl_toolhelp():
                if pid in (0, me):
                    continue
                cpu, created, mem, exe, session = _pl_proc_open_info(pid)
                pct = None
                if cpu is not None and first.get(pid) is not None:
                    pct = round(max(0.0, (cpu - first[pid]) / 1e7 / wall / ncpu * 100.0), 1)
                out.append({"pid": pid, "ppid": ppid, "name": name, "exe": exe, "cpu_pct": pct, "mem_mb": mem,
                            "create_time": created, "session": session, "threads": threads,
                            "protected": name.lower() in PROCESS_PROTECTED or pid == 4})
        except Exception:
            log_exc("process_list")
    out.sort(key=lambda d: ((d.get("cpu_pct") or 0.0), (d.get("mem_mb") or 0.0)), reverse=True)
    return out


def _pl_proc_lookup(pid):
    if _PL_FAKE:
        for n, p, _c, _m in _PL_DEMO_PROCS:
            if p == pid and pid not in set(plat_sim_get("proc|killed", []) or []):
                return {"name": n, "create_time": None, "session": 1}
        return None
    if HAVE_PSUTIL:
        try:
            p = psutil.Process(pid)
            return {"name": p.name(), "create_time": p.create_time(), "session": None}
        except Exception:
            return None
    for p, _pp, n, _th in _pl_toolhelp():
        if p == pid:
            _cpu, created, _mem, _exe, session = _pl_proc_open_info(pid)
            return {"name": n, "create_time": created, "session": session}
    return None


def process_kill(pid, create_time=None):
    """End one process. Refuses system/protected processes, other sessions, VOLT itself and a reused PID
    (pass the create_time from process_list). Waits up to 3 s for the exit. True only when it is gone."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid in (0, 4) or pid == os.getpid() or pid == os.getppid():
        return False
    info = _pl_proc_lookup(pid)
    if not info:
        return False
    if (info.get("name") or "").lower() in PROCESS_PROTECTED:
        log("process_kill refused protected %s (%d)" % (info.get("name"), pid), level="warn")
        return False
    if create_time is not None and info.get("create_time") is not None and \
            abs(float(info["create_time"]) - float(create_time)) > 1.0:
        log("process_kill refused: pid %d was reused" % pid, level="warn")
        return False
    if DRY_RUN:
        killed = plat_sim_get("proc|killed", []) or []
        killed.append(pid)
        plat_sim_set("proc|killed", killed)
        return True
    if IS_WIN:
        try:
            k = "kernel32"
            sid = _pl_fn(k, "ProcessIdToSessionId", W_BOOL, [W_DWORD, ctypes.c_void_p])
            mine, theirs = W_DWORD(0), W_DWORD(0)
            if sid(os.getpid(), ctypes.byref(mine)) and sid(pid, ctypes.byref(theirs)) and \
                    int(theirs.value) != int(mine.value):
                log("process_kill refused: pid %d is in another session" % pid, level="warn")
                return False
            h = _pl_fn(k, "OpenProcess", ctypes.c_void_p, [W_DWORD, W_BOOL, W_DWORD])(0x0001 | 0x00100000 | 0x1000,
                                                                                     0, pid)
            if not h:
                log("process_kill OpenProcess %d error %s" % (pid, _pl_lasterr()), level="warn")
                return False
            try:
                if not _pl_fn(k, "TerminateProcess", W_BOOL, [ctypes.c_void_p, W_DWORD])(h, 1):
                    log("TerminateProcess %d error %s" % (pid, _pl_lasterr()), level="warn")
                    return False
                return _pl_fn(k, "WaitForSingleObject", W_DWORD, [ctypes.c_void_p, W_DWORD])(h, 3000) == 0
            finally:
                _pl_close(h)
        except Exception:
            log_exc("process_kill")
            return False
    if HAVE_PSUTIL:
        try:
            p = psutil.Process(pid)
            p.terminate()
            p.wait(3)
            return True
        except Exception:
            return False
    return False


# ---------------------------------------------------------------------------
# OS, CPU, memory, SMBIOS, GPUs, hardware detection
# ---------------------------------------------------------------------------

def os_info():
    """{caption, build, ubr, display_version, edition, product_name, win11}. Registry, locale-free.
    (ProductName says 'Windows 10' on Windows 11: the caption is fixed from the build number.)"""
    key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    vals = {}
    for n in ("ProductName", "CurrentBuildNumber", "CurrentBuild", "UBR", "DisplayVersion", "EditionID",
              "ReleaseId"):
        ok, v, _t = reg_read("HKLM", key, n)
        vals[n] = v if ok else None
    if not IS_WIN and not DEMO and not vals.get("CurrentBuildNumber"):
        return {"caption": "%s %s" % (platform.system(), platform.release()), "build": None, "ubr": None,
                "display_version": None, "edition": None, "product_name": None, "win11": False}
    build = str(vals.get("CurrentBuildNumber") or vals.get("CurrentBuild") or "")
    b = safe_int(build, 0) or 0
    prod = str(vals.get("ProductName") or "Windows")
    if b >= 22000:
        prod = prod.replace("Windows 10", "Windows 11")
    caption = prod if prod.startswith("Microsoft") else "Microsoft " + prod
    return {"caption": caption, "build": build or None, "ubr": safe_int(vals.get("UBR")),
            "display_version": vals.get("DisplayVersion") or vals.get("ReleaseId"),
            "edition": vals.get("EditionID"), "product_name": vals.get("ProductName"), "win11": b >= 22000}


class W_MEMORYSTATUSEX(ctypes.Structure):  # 64 bytes
    _fields_ = [("dwLength", W_DWORD), ("dwMemoryLoad", W_DWORD), ("ullTotalPhys", W_QWORD),
                ("ullAvailPhys", W_QWORD), ("ullTotalPageFile", W_QWORD), ("ullAvailPageFile", W_QWORD),
                ("ullTotalVirtual", W_QWORD), ("ullAvailVirtual", W_QWORD), ("ullAvailExtendedVirtual", W_QWORD)]


def plat_memory_status():
    """{total_gb, avail_gb, used_gb, pct} (GlobalMemoryStatusEx / psutil / demo). Fast, used by the sensors."""
    if DEMO:
        t = time.time() - _PL_T0
        used = 21.8 + 1.2 * abs(math.sin(t / 30.0))
        return {"total_gb": 39.7, "avail_gb": round(39.7 - used, 1), "used_gb": round(used, 1),
                "pct": round(100.0 * used / 39.7, 1)}
    try:
        if IS_WIN:
            m = W_MEMORYSTATUSEX()
            m.dwLength = ctypes.sizeof(m)
            if _pl_fn("kernel32", "GlobalMemoryStatusEx", W_BOOL, [ctypes.c_void_p])(ctypes.byref(m)):
                tot, av = m.ullTotalPhys / 1073741824.0, m.ullAvailPhys / 1073741824.0
                return {"total_gb": round(tot, 1), "avail_gb": round(av, 1), "used_gb": round(tot - av, 1),
                        "pct": float(m.dwMemoryLoad)}
        if HAVE_PSUTIL:
            vm = psutil.virtual_memory()
            return {"total_gb": round(vm.total / 1073741824.0, 1), "avail_gb": round(vm.available / 1073741824.0, 1),
                    "used_gb": round((vm.total - vm.available) / 1073741824.0, 1), "pct": float(vm.percent)}
    except Exception:
        log_exc("plat_memory_status")
    return {"total_gb": None, "avail_gb": None, "used_gb": None, "pct": None}


def smbios_raw():
    """Raw SMBIOS via GetSystemFirmwareTable('RSMB'): no admin, no WMI, no PowerShell."""
    if not IS_WIN or DEMO:
        return b""
    try:
        f = _pl_fn("kernel32", "GetSystemFirmwareTable", W_DWORD, [W_DWORD, W_DWORD, ctypes.c_void_p, W_DWORD])
        n = f(0x52534D42, 0, None, 0)
        if not n:
            return b""
        buf = ctypes.create_string_buffer(n)
        got = f(0x52534D42, 0, buf, n)
        return buf.raw[:got] if got else b""
    except Exception:
        log_exc("smbios_raw")
        return b""


def smbios_memory_devices(raw):
    """Parse SMBIOS type 17 records (RawSMBIOSData blob, 8-byte header). Per stick: locator, bank, size_mb, type
    (0x22 = DDR5), form (0x0D SODIMM), speed (rated), configured, maker, part. Empty slots are skipped."""
    if not raw or len(raw) < 8:
        return []
    length = struct.unpack_from("<I", raw, 4)[0]
    data = raw[8:8 + length]
    out = []
    i = 0
    while i + 4 <= len(data):
        t, ln = data[i], data[i + 1]
        if ln < 4 or i + ln > len(data):
            break
        j = i + ln
        while j + 1 < len(data) and not (data[j] == 0 and data[j + 1] == 0):
            j += 1
        strings = data[i + ln:j].split(b"\x00")

        def s(idx, _st=strings):
            return _st[idx - 1].decode("ascii", "replace").strip() if 0 < idx <= len(_st) else ""
        if t == 17 and ln >= 0x1B:
            size = struct.unpack_from("<H", data, i + 0x0C)[0]
            if size == 0x7FFF and ln >= 0x20:
                size_mb = struct.unpack_from("<I", data, i + 0x1C)[0] & 0x7FFFFFFF
            elif size in (0, 0xFFFF):
                size_mb = 0
            elif size & 0x8000:
                size_mb = (size & 0x7FFF) // 1024  # value in KB
            else:
                size_mb = size
            speed = struct.unpack_from("<H", data, i + 0x15)[0]
            conf = struct.unpack_from("<H", data, i + 0x20)[0] if ln >= 0x22 else 0
            if speed == 0xFFFF and ln >= 0x58:
                speed = struct.unpack_from("<I", data, i + 0x54)[0]
            if conf == 0xFFFF and ln >= 0x5C:
                conf = struct.unpack_from("<I", data, i + 0x58)[0]
            if size_mb:
                out.append({"locator": s(data[i + 0x10]), "bank": s(data[i + 0x11]), "size_mb": size_mb,
                            "type": data[i + 0x12], "form": data[i + 0x0E], "speed": speed or None,
                            "configured": conf or None, "maker": s(data[i + 0x17]) or None,
                            "part": s(data[i + 0x1A]) or None})
        i = j + 2
        if t == 127:
            break
    return out


def _pl_ram_modules_ps():
    script = ("$m=@(Get-CimInstance Win32_PhysicalMemory | ForEach-Object { [pscustomobject]@{"
              "locator=[string]$_.DeviceLocator; bank=[string]$_.BankLabel; size_mb=[int64]($_.Capacity/1MB);"
              "type=[int]$_.SMBIOSMemoryType; form=[int]$_.FormFactor; speed=[int]$_.Speed;"
              "configured=[int]$_.ConfiguredClockSpeed; maker=[string]$_.Manufacturer;"
              "part=([string]$_.PartNumber).Trim() } });"
              "ConvertTo-Json -Compress -Depth 3 -InputObject $m")
    obj = ps_json(script, timeout=40)
    if isinstance(obj, dict):
        obj = [obj]
    return [o for o in (obj or []) if isinstance(o, dict) and o.get("size_mb")]


def _pl_parse_cores(buf):
    """Parse GetLogicalProcessorInformationEx(RelationProcessorCore) records:
    {cores, threads, p_cores, e_cores, classes}. Hybrid CPUs report a higher EfficiencyClass for P-cores."""
    cores, threads, classes = 0, 0, []
    i = 0
    n = len(buf)
    while i + 8 <= n:
        rel, size = struct.unpack_from("<II", buf, i)
        if size < 32 or i + size > n:
            break
        if rel == 0:  # RelationProcessorCore
            eff = buf[i + 9]
            groups = struct.unpack_from("<H", buf, i + 30)[0]
            th = 0
            for g in range(groups):
                off = i + 32 + g * 16
                if off + 8 <= n:
                    th += bin(struct.unpack_from("<Q", buf, off)[0]).count("1")
            cores += 1
            threads += max(1, th)
            classes.append(eff)
        i += size
    res = {"cores": cores or None, "threads": threads or None, "p_cores": None, "e_cores": None,
           "classes": sorted(set(classes))}
    if classes and len(set(classes)) > 1:
        top = max(classes)
        res["p_cores"] = sum(1 for c in classes if c == top)
        res["e_cores"] = cores - res["p_cores"]
    elif classes:
        res["p_cores"], res["e_cores"] = cores, 0
    return res


def _pl_cpu_cores():
    try:
        f = _pl_fn("kernel32", "GetLogicalProcessorInformationEx", W_BOOL, [ctypes.c_int, ctypes.c_void_p,
                                                                            ctypes.c_void_p])
        need = W_DWORD(0)
        f(0, None, ctypes.byref(need))
        if not need.value:
            return None
        buf = ctypes.create_string_buffer(need.value)
        if not f(0, buf, ctypes.byref(need)):
            return None
        return _pl_parse_cores(buf.raw[:need.value])
    except Exception:
        log_exc("cpu cores")
        return None


# Official specs (Intel ARK). Only the i7-13620H row was verified on ARK during the review; other rows are marked
# verified False and are used as hints only.
_PL_CPU_TABLE = {
    "i7-13620h": (5200, 6, 4, "Raptor Lake-H", True), "i5-13420h": (5200, 4, 4, "Raptor Lake-H", False),
    "i5-13500h": (5200, 4, 8, "Raptor Lake-H", False), "i5-13600h": (5200, 4, 8, "Raptor Lake-H", False),
    "i7-13700h": (5200, 6, 8, "Raptor Lake-H", False), "i7-13800h": (5200, 6, 8, "Raptor Lake-H", False),
    "i9-13900h": (5200, 6, 8, "Raptor Lake-H", False), "i5-13450hx": (4800, 6, 4, "Raptor Lake-HX", False),
    "i5-13500hx": (4800, 6, 8, "Raptor Lake-HX", False), "i7-13650hx": (4800, 6, 8, "Raptor Lake-HX", False),
    "i7-13700hx": (4800, 8, 8, "Raptor Lake-HX", False), "i7-13850hx": (5600, 8, 12, "Raptor Lake-HX", False),
    "i9-13900hx": (5600, 8, 16, "Raptor Lake-HX", False), "i9-13950hx": (5600, 8, 16, "Raptor Lake-HX", False),
    "i9-13980hx": (5600, 8, 16, "Raptor Lake-HX", False), "i5-14450hx": (4800, 6, 4, "Raptor Lake-HX R", False),
    "i5-14500hx": (4800, 6, 8, "Raptor Lake-HX R", False), "i7-14650hx": (5600, 8, 8, "Raptor Lake-HX R", False),
    "i7-14700hx": (5600, 8, 12, "Raptor Lake-HX R", False), "i9-14900hx": (5600, 8, 16, "Raptor Lake-HX R", False),
    "i5-12450h": (4800, 4, 4, "Alder Lake-H", False), "i7-12700h": (4800, 6, 8, "Alder Lake-H", False),
    "core 5 210h": (5200, 4, 4, "Raptor Lake-H R", False), "core 7 240h": (5200, 6, 4, "Raptor Lake-H R", False),
    "i5-13600k": (5600, 6, 8, "Raptor Lake-S", False), "i7-13700k": (5600, 8, 8, "Raptor Lake-S", False),
    "i9-13900k": (5600, 8, 16, "Raptor Lake-S", False), "i5-14600k": (5600, 6, 8, "Raptor Lake-S R", False),
    "i7-14700k": (5600, 8, 12, "Raptor Lake-S R", False), "i9-14900k": (5600, 8, 16, "Raptor Lake-S R", False),
}
_PL_CPU_RULES = [  # (regex, max_mem_mts, family) fallbacks when the model is not in the table
    (r"i[3579]-1[34]\d{3}hx", None, "Raptor Lake-HX"), (r"i[3579]-13\d{3}h\b", 5200, "Raptor Lake-H"),
    (r"i[3579]-12\d{3}h\b", 4800, "Alder Lake-H"), (r"i[3579]-1[34]\d{3}(k|kf|f|t)?\b", 5600, "Raptor Lake-S"),
    (r"i[3579]-12\d{3}(k|kf|f|t)?\b", 4800, "Alder Lake-S"), (r"ultra [3579] 2\d\d(k|hx)\b", 6400, "Arrow Lake"),
    (r"ultra [3579] 1\d\dh\b", 5600, "Meteor Lake-H"),
]


def cpu_spec(cpu_name):
    """{max_mem_mts, p_cores, e_cores, family, mobile, verified}. Unknown CPU -> Nones (no claim is made)."""
    name = re.sub(r"\s+", " ", str(cpu_name or "").lower())
    res = {"max_mem_mts": None, "p_cores": None, "e_cores": None, "family": None, "mobile": None, "verified": False}
    m = re.search(r"(i[3579]-\d{4,5}[a-z]{0,2}\d?|core [3579] \d{3}[a-z]{0,2}|ultra [3579] \d{3}[a-z]{0,2})", name)
    model = m.group(1) if m else ""
    if model in _PL_CPU_TABLE:
        mx, p, e, fam, ver = _PL_CPU_TABLE[model]
        res.update(max_mem_mts=mx, p_cores=p, e_cores=e, family=fam, verified=ver)
    else:
        for rx, mx, fam in _PL_CPU_RULES:
            if re.search(rx, name):
                res.update(max_mem_mts=mx, family=fam)
                break
    if model:
        sm = re.search(r"\d{3,5}([a-z]{0,2}\d?)$", model)
        suf = sm.group(1) if sm else ""
        res["mobile"] = bool(re.match(r"^(h|hx|hs|hk|u|p|v|y|g\d|qm|mq)$", suf))
    elif re.search(r"ryzen \d \d{4}(h|hs|hx|u)\b", name):
        res["mobile"] = True
    return res


def ram_verdict(hw):
    """RAM speed and channel verdict from hw_detect(): status at_rated | cpu_limited (running at the CPU's official
    maximum: NOT an XMP problem) | below_rated | unknown, plus flex_mode for mixed stick sizes. text: L."""
    hw = hw or {}
    mods = [m for m in (hw.get("ram_modules") or []) if m.get("size_mb")]
    conf = max([m.get("configured") or 0 for m in mods] or [0]) or (hw.get("ram_mts") or 0)
    rated = max([m.get("speed") or 0 for m in mods] or [0]) or (hw.get("ram_spd_mts") or 0)
    spec = cpu_spec(hw.get("cpu"))
    cpu_max = hw.get("cpu_max_mem_mts") or spec.get("max_mem_mts")
    laptop = bool(hw.get("laptop"))
    sizes = sorted(m["size_mb"] for m in mods)
    soldered = any((m.get("form") or 0) == 0x0B for m in mods)
    if not conf or not rated:
        st = "unknown"
    elif conf >= rated - 100:
        st = "at_rated"
    elif cpu_max and conf >= cpu_max - 100:
        st = "cpu_limited"
    elif laptop:
        st = "unknown"  # the OEM firmware decides; never tell a laptop user to enable XMP
    else:
        st = "below_rated"
    flex = len(sizes) >= 2 and len(set(sizes)) > 1
    dual = len(sizes) >= 2 or soldered or bool(hw.get("ram_dual_channel"))
    total_gb = round(sum(sizes) / 1024.0, 1) if sizes else hw.get("ram_gb")
    dual_gb = single_gb = None
    if len(sizes) == 2:
        dual_gb = round(2 * sizes[0] / 1024.0, 1)
        single_gb = round((sizes[1] - sizes[0]) / 1024.0, 1)
    cpu_short = re.sub(r"^.*?(i[3579]-\w+|Core \w+ \w+|Ultra \w+ \w+|Ryzen.*)$", r"\1", str(hw.get("cpu") or "CPU"))
    texts = {
        "at_rated": L("RAM runs at its rated speed (%d MT/s)." % conf,
                      "A RAM roda na velocidade nominal (%d MT/s)." % conf),
        "cpu_limited": L("RAM runs at %d MT/s, the maximum the %s supports. The sticks are rated %d, but the CPU "
                         "caps them. Nothing to fix (this is not an XMP problem)." % (conf, cpu_short, rated),
                         "A RAM roda a %d MT/s, o máximo que o %s suporta. Os pentes são de %d, mas o processador "
                         "limita. Nada a corrigir (não é problema de XMP)." % (conf, cpu_short, rated)),
        "below_rated": L("RAM runs at %d MT/s but is rated %d. Enabling XMP/EXPO in the BIOS usually gives the rated "
                         "speed." % (conf, rated),
                         "A RAM roda a %d MT/s, mas é de %d. Ativar o XMP/EXPO na BIOS normalmente libera a velocidade "
                         "nominal." % (conf, rated)),
        "unknown": L("Could not compare the RAM speed with its rating.",
                     "Não deu para comparar a velocidade da RAM com a nominal."),
    }
    flex_text = None
    if flex and dual_gb is not None:
        desc = " + ".join("%d GB" % round(s / 1024.0) for s in sizes)
        flex_text = L("The two sticks have different sizes (%s). Only %g GB works in dual channel; the other %g GB "
                      "runs in single channel, which can slow down games that land there. A matched pair (two equal "
                      "sticks) makes all memory dual channel." % (desc, dual_gb, single_gb),
                      "Os dois pentes têm tamanhos diferentes (%s). Só %g GB funcionam em dual channel; os outros "
                      "%g GB rodam em single channel, o que pode deixar jogos mais lentos quando caem nessa parte. Um "
                      "par igual (dois pentes do mesmo tamanho) deixa toda a memória em dual channel." %
                      (desc, dual_gb, single_gb))
    return {"status": st, "configured": conf or None, "rated": rated or None, "cpu_max": cpu_max,
            "cpu_max_verified": bool(spec.get("verified")), "flex_mode": flex, "sizes_mb": sizes,
            "dual_channel": dual, "dual_gb": dual_gb, "single_gb": single_gb, "total_gb": total_gb,
            "text": texts[st], "flex_text": flex_text}


def _pl_iso_date(s):
    """'04/18/2025' or '6-2-2026' (M/D/Y as Windows stores it) -> '2025-04-18'."""
    m = re.match(r"^\s*(\d{1,2})[/-](\d{1,2})[/-](\d{4})", str(s or ""))
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))
    m = re.match(r"^\s*(\d{4})(\d{2})(\d{2})", str(s or ""))  # CIM style 20250418000000.000000+000
    return "%s-%s-%s" % m.groups() if m else None


_PL_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


def _pl_gpu_list():
    """Display adapters from the registry class key: [{name, vendor, driver, driver_win, driver_date, discrete,
    vram_mb}]. Locale-free and fast (no PowerShell)."""
    if _PL_FAKE:
        return [{"name": "Intel(R) UHD Graphics", "vendor": "Intel", "driver": "32.0.101.6881",
                 "driver_win": "32.0.101.6881", "driver_date": "2025-06-10", "discrete": False, "vram_mb": 128},
                {"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "vendor": "NVIDIA", "driver": "592.82",
                 "driver_win": "32.0.15.9282", "driver_date": "2026-06-02", "discrete": True, "vram_mb": 8188}]
    out = []
    for sub in reg_subkeys("HKLM", _PL_DISPLAY_CLASS):
        if not re.match(r"^\d{4}$", sub):
            continue
        vals = reg_values("HKLM", _PL_DISPLAY_CLASS + "\\" + sub)
        mid = str((vals.get("MatchingDeviceId") or ("", 0))[0] or "")
        if not mid.lower().startswith("pci\\ven_"):
            continue  # skip virtual / remote / basic display adapters
        vm = re.search(r"ven_([0-9a-f]{4})", mid, re.I)
        vendor = _PL_GPU_VENDOR.get(vm.group(1).upper(), vm.group(1)) if vm else None
        name = str((vals.get("DriverDesc") or ("", 0))[0] or "")
        drv = str((vals.get("DriverVersion") or ("", 0))[0] or "")
        vram = None
        for key in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
            if key in vals:
                v = vals[key][0]
                if isinstance(v, (bytes, bytearray)):
                    v = int.from_bytes(bytes(v)[:8], "little")
                if isinstance(v, int) and v > 0:
                    vram = int(v // 1048576)
                    break
        if vendor == "NVIDIA":
            discrete = True
        elif vendor == "AMD":
            discrete = "Radeon(TM) Graphics" not in name and "Radeon Graphics" not in name
        elif vendor == "Intel":
            discrete = bool(re.search(r"\bArc\b.*\bA\d{3}", name))
        else:
            discrete = False
        out.append({"name": name, "vendor": vendor, "driver": nv_driver_from_windows(drv) if vendor == "NVIDIA"
                    else drv, "driver_win": drv, "driver_date": _pl_iso_date((vals.get("DriverDate") or ("", 0))[0]),
                    "discrete": discrete, "vram_mb": vram})
    return out


def _pl_hw_fingerprint():
    """Cheap identity of the parts that invalidate the hardware cache (BIOS, OS build, GPU drivers)."""
    bios = reg_read("HKLM", r"HARDWARE\DESCRIPTION\System\BIOS", "BIOSVersion")[1]
    osv = os_info()
    drivers = []
    if not _PL_FAKE:
        for sub in reg_subkeys("HKLM", _PL_DISPLAY_CLASS):
            if re.match(r"^\d{4}$", sub):
                drivers.append(str(reg_read("HKLM", _PL_DISPLAY_CLASS + "\\" + sub, "DriverVersion")[1]))
    return "%s|%s.%s|%s" % (bios, osv.get("build"), osv.get("ubr"), ",".join(sorted(drivers)))


ANTICHEAT_DEFS = [
    ("faceit", "FACEIT Anti-Cheat", ("FACEIT", "FACEITService"), True, True),
    ("vanguard", "Riot Vanguard", ("vgk", "vgc"), True, True),
    ("battleye", "BattlEye", ("BEService", "BEDaisy"), False, True),
    ("eac", "Easy Anti-Cheat", ("EasyAntiCheat",), False, True),
    ("eac_eos", "Easy Anti-Cheat (Epic Online Services)", ("EasyAntiCheat_EOS",), False, True),
    ("ea_javelin", "EA Javelin", ("EAAntiCheatService",), False, False),
    ("esea", "ESEA", ("ESEADriver2",), False, False),
    ("punkbuster", "PunkBuster", ("PnkBstrA", "PnkBstrB"), False, False),
    ("nprotect", "nProtect GameGuard", ("npggsvc",), False, False),
    ("mhyprot", "miHoYo Protect", ("mhyprot2", "mhyprot3"), False, False),
    ("xigncode", "XIGNCODE3", ("xhunter1",), False, False),
]


def detect_anticheat():
    """Anti-cheats from HKLM\\SYSTEM\\CurrentControlSet\\Services\\<name> (drivers AND services, running or not;
    no psutil). Always lists FACEIT, Vanguard, BattlEye, EAC and EOS EAC (present True/False); others only when
    present. needs_vbs: keep VBS / Memory Integrity / TPM / Secure Boot on. 'declared' comes from the setting
    anticheat_declared (games he plays on another PC or not installed yet)."""
    declared = settings_get("anticheat_declared", []) or []
    out = []
    for aid, name, keys, needs_vbs, always in ANTICHEAT_DEFS:
        found = []
        for k in keys:
            base = "SYSTEM\\CurrentControlSet\\Services\\" + k
            ok_t, typ, _t1 = reg_read("HKLM", base, "Type")
            ok_s, start, _t2 = reg_read("HKLM", base, "Start")
            ok_i, img, _t3 = reg_read("HKLM", base, "ImagePath")
            if ok_t or ok_s or ok_i or (not _PL_FAKE and reg_key_exists("HKLM", base)):
                found.append({"key": k, "type": typ if ok_t else None, "start": SERVICE_START_NAMES.get(start)
                              if ok_s else None, "image": str(img) if ok_i else None})
        present = bool(found)
        if not present and not always and aid not in declared:
            continue
        kind = None
        if found:
            kind = "driver" if any(isinstance(f["type"], int) and f["type"] & 0x3 for f in found) else "service"
        running = None
        if present and not _PL_FAKE:
            running = any(service_info(f["key"]).get("status") == "running" for f in found)
        elif present:
            running = False
        out.append({"id": aid, "name": name, "kind": kind, "present": present, "needs_vbs": needs_vbs,
                    "declared": aid in declared, "running": running, "keys": found})
    return out


_PL_HW = {"mem": None}
_PL_HW_LOCK = threading.RLock()
_PL_HW_SCHEMA = 3
_PL_HW_FILE = os.path.join(DATA_DIR, "hardware.json")


def _pl_hw_demo():
    mods = [{"locator": "DIMM 0", "bank": "BANK 0", "size_mb": 8192, "type": 0x22, "form": 0x0D, "speed": 5600,
             "configured": 5200, "maker": "Samsung", "part": "M425R1GB4PB0-CWMOL"},
            {"locator": "DIMM 0", "bank": "BANK 2", "size_mb": 32768, "type": 0x22, "form": 0x0D, "speed": 5600,
             "configured": 5200, "maker": None, "part": None}]
    gi = gpu_info()
    return {
        "schema": _PL_HW_SCHEMA, "demo": True, "scanned_at": now_iso(), "fingerprint": "demo",
        "cpu": "13th Gen Intel(R) Core(TM) i7-13620H", "cpu_vendor": "Intel", "cpu_family": "Raptor Lake-H",
        "cores": 10, "threads": 16, "p_cores": 6, "e_cores": 4, "cpu_base_mhz": 2400, "cpu_max_mem_mts": 5200,
        "laptop": True, "modern_standby": True, "model": "HP OMEN by HP Gaming Laptop 16-wd0xxx", "board": "HP 8BA9",
        "bios": "F.26", "bios_date": "2025-04-18", "ram_gb": 39.7, "ram_installed_gb": 40.0, "ram_mts": 5200,
        "ram_spd_mts": 5600, "ram_sticks": 2, "ram_dual_channel": True, "ram_flex": True, "ram_modules": mods,
        "gpus": _pl_gpu_list(), "hybrid": True, "gpu": "NVIDIA GeForce RTX 4060 Laptop GPU", "gpu_driver": "592.82",
        "gpu_nv": gi, "os_caption": "Microsoft Windows 11 Home", "os_build": "26200", "os_ubr": 6899,
        "os_display_version": "25H2", "os_edition": "Core",
        "sources": {"cpu": "registry", "cores": "GetLogicalProcessorInformationEx", "ram": "smbios",
                    "gpus": "registry", "gpu_nv": "nvidia-smi", "displays": "ccd", "os": "registry",
                    "laptop": "GetPwrCapabilities"},
        "took_ms": {},
    }


def _pl_hw_collect():
    took = {}
    src = {}

    def timed(label, fn, *a):
        t0 = time.time()
        try:
            return fn(*a)
        except Exception:
            log_exc("hw_detect %s" % label)
            return None
        finally:
            took[label] = int((time.time() - t0) * 1000)

    if _PL_FAKE:
        return _pl_hw_demo()
    hw = {"schema": _PL_HW_SCHEMA, "demo": False, "scanned_at": now_iso()}
    cpu_key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
    name = reg_read("HKLM", cpu_key, "ProcessorNameString")[1]
    if not name:
        name = platform.processor() or "unknown"
        src["cpu"] = "platform"
    else:
        src["cpu"] = "registry"
    name = re.sub(r"\s+", " ", str(name)).strip()
    vend = str(reg_read("HKLM", cpu_key, "VendorIdentifier")[1] or name)
    spec = cpu_spec(name)
    hw.update(cpu=name, cpu_vendor="Intel" if "intel" in vend.lower() else ("AMD" if "amd" in vend.lower() else None),
              cpu_family=spec.get("family"), cpu_base_mhz=safe_int(reg_read("HKLM", cpu_key, "~MHz")[1]),
              cpu_max_mem_mts=spec.get("max_mem_mts"))
    cores = timed("cores", _pl_cpu_cores) if IS_WIN else None
    if cores and cores.get("cores"):
        src["cores"] = "GetLogicalProcessorInformationEx"
        hw.update(cores=cores["cores"], threads=cores["threads"], p_cores=cores["p_cores"], e_cores=cores["e_cores"])
    else:
        src["cores"] = "fallback"
        logical = os.cpu_count() or None
        phys = psutil.cpu_count(logical=False) if HAVE_PSUTIL else None
        hw.update(cores=phys or (spec["p_cores"] + spec["e_cores"] if spec.get("p_cores") else None),
                  threads=logical, p_cores=spec.get("p_cores"), e_cores=spec.get("e_cores"))
    if hw.get("p_cores") and spec.get("p_cores") and hw["p_cores"] == hw.get("cores") and spec.get("e_cores"):
        # some builds report one efficiency class: trust the spec table for a known hybrid model
        hw.update(p_cores=spec["p_cores"], e_cores=spec["e_cores"])
    bios_key = r"HARDWARE\DESCRIPTION\System\BIOS"
    bv = dict((n, reg_read("HKLM", bios_key, n)[1]) for n in ("SystemManufacturer", "SystemProductName",
                                                              "BaseBoardManufacturer", "BaseBoardProduct",
                                                              "BIOSVersion", "BIOSReleaseDate"))
    hw.update(model=" ".join(str(x).strip() for x in (bv["SystemManufacturer"], bv["SystemProductName"]) if x) or None,
              board=" ".join(str(x).strip() for x in (bv["BaseBoardManufacturer"], bv["BaseBoardProduct"]) if x)
              or None, bios=str(bv["BIOSVersion"]).strip() if bv["BIOSVersion"] else None,
              bios_date=_pl_iso_date(bv["BIOSReleaseDate"]))
    plat = timed("platform", power_platform) or {}
    hw.update(laptop=bool(plat.get("laptop")) or bool(spec.get("mobile")), modern_standby=plat.get("modern_standby"))
    src["laptop"] = "GetPwrCapabilities"
    mem = plat_memory_status()
    mods = timed("smbios", lambda: smbios_memory_devices(smbios_raw())) or []
    src["ram"] = "smbios"
    if not mods:
        mods = timed("ram_cim", _pl_ram_modules_ps) or []
        src["ram"] = "cim" if mods else "none"
    sizes = [m.get("size_mb") or 0 for m in mods]
    hw.update(ram_gb=mem.get("total_gb"), ram_installed_gb=round(sum(sizes) / 1024.0, 1) if sizes else None,
              ram_mts=max([m.get("configured") or 0 for m in mods] or [0]) or None,
              ram_spd_mts=max([m.get("speed") or 0 for m in mods] or [0]) or None, ram_sticks=len(mods),
              ram_dual_channel=len(mods) >= 2 or any((m.get("form") or 0) == 0x0B for m in mods),
              ram_flex=len(set(sizes)) > 1 and len(sizes) >= 2, ram_modules=mods)
    gpus = timed("gpus", _pl_gpu_list) or []
    src["gpus"] = "registry"
    gi = timed("gpu_nv", gpu_info) or {}
    src["gpu_nv"] = "nvidia-smi" if gi.get("ok") else "none"
    for g in gpus:
        if g["vendor"] == "NVIDIA" and gi.get("ok") and gi.get("driver"):
            g["driver"] = gi["driver"]
        if g["vendor"] == "NVIDIA" and gi.get("vram_mb"):
            g["vram_mb"] = gi["vram_mb"]
    disc = [g for g in gpus if g.get("discrete")]
    hw.update(gpus=gpus, hybrid=bool(disc) and any(not g.get("discrete") for g in gpus),
              gpu=(disc[0]["name"] if disc else (gpus[0]["name"] if gpus else gi.get("name"))),
              gpu_driver=(disc[0]["driver"] if disc else (gpus[0]["driver"] if gpus else gi.get("driver"))),
              gpu_nv=gi)
    osv = timed("os", os_info) or {}
    src["os"] = "registry"
    hw.update(os_caption=osv.get("caption"), os_build=osv.get("build"), os_ubr=osv.get("ubr"),
              os_display_version=osv.get("display_version"), os_edition=osv.get("edition"))
    hw["fingerprint"] = timed("fingerprint", _pl_hw_fingerprint)
    hw["sources"] = src
    hw["took_ms"] = took
    return hw


def _pl_hw_live(hw):
    """Fast parts refreshed on every call (screens and anti-cheats change without a BIOS/driver change)."""
    hw["displays"] = display_paths()
    hw["refresh_hz"] = primary_refresh_hz(hw["displays"])
    hw["anticheats"] = detect_anticheat()
    hw["sources"] = dict(hw.get("sources") or {}, displays="demo" if _PL_FAKE else "ccd")
    return hw


def hw_detect(force=False):
    """Hardware dict (ARCHITECTURE section 5 + extras: ram_modules, ram_flex, gpu_nv, refresh_hz, sources,
    took_ms). Cached in memory and in DATA_DIR/hardware.json; the file cache is reused while the BIOS, OS build
    and GPU drivers are unchanged. Displays and anti-cheats are re-read on every call."""
    with _PL_HW_LOCK:
        if not force and _PL_HW["mem"]:
            return _pl_hw_live(copy.deepcopy(_PL_HW["mem"]))
        hw = None
        if not force:
            cached = read_json(_PL_HW_FILE, None)
            if isinstance(cached, dict) and cached.get("schema") == _PL_HW_SCHEMA and \
                    bool(cached.get("demo")) == _PL_FAKE:
                try:
                    if _PL_FAKE or cached.get("fingerprint") == _pl_hw_fingerprint():
                        hw = cached
                except Exception:
                    hw = None
        if hw is None:
            t0 = time.time()
            hw = _pl_hw_collect()
            hw["took_ms"] = dict(hw.get("took_ms") or {}, total=int((time.time() - t0) * 1000))
            try:
                write_json(_PL_HW_FILE, hw)
            except Exception:
                log_exc("hw_detect cache write")
        _PL_HW["mem"] = copy.deepcopy(hw)
        return _pl_hw_live(hw)


