# ===========================================================================
# MODULE 85_launcher.py
# ===========================================================================
# -*- coding: utf-8 -*-
# 85_launcher.py  [B6]  Elevation, the Edge --app window, session file, single instance.
#
# Flow (reports/S8_ui_arch.md section 1, R6_entry_exports.md section 1):
#   VOLT.bat -> python volt.py (UNELEVATED launcher)
#     1. a live backend already? (session.json + /api/ping) -> ask it for a one-time window key, open a window, exit
#     2. ShellExecuteExW("runas", python, "volt.py --serve --elevated ...")  -> one UAC prompt
#        config travels as ARGUMENTS (the environment does not cross UAC)
#     3. wait for session.json from the new backend, ask for a window key, open Edge ourselves (so the browser is
#        never elevated), exit
#     UAC "No" -> start a non-elevated backend in read-only "limited mode" (banner + "Reiniciar como administrador")
#   Already elevated (admin terminal): serve in-process and open the window with run_deelevated() (explorer's token),
#   falling back to a plain msedge launch (Edge de-elevates itself) and then to the default browser.
# Windows code here is compile-checked on Linux; struct sizes are asserted in tests/test_server.py.

import http.client as _launch_http

LAUNCH_WINDOW_SIZE = {"ui": (1440, 920), "gpu": (1280, 800)}
LAUNCH_SESSION_WAIT_S = 60.0
_LAUNCH_ERROR_CANCELLED = 1223          # ShellExecuteEx: the user answered No to UAC
_LAUNCH_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_LAUNCH_SEE_MASK_NOASYNC = 0x00000100
_LAUNCH_SW_HIDE = 0
_LAUNCH_SW_SHOWNORMAL = 1
_LAUNCH_SYNCHRONIZE = 0x00100000
_LAUNCH_CREATE_NEW_PROCESS_GROUP = 0x00000200
_LAUNCH_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


class _LaunchArgParser(argparse.ArgumentParser):
    def error(self, message):                                  # no usage dump + exit: raise, the caller recovers
        raise ValueError(message)


def launch_parse_args(argv):
    """Flags only the launcher/server/CLI need (00_header's parser ignores unknown ones)."""
    p = _LaunchArgParser(add_help=False, allow_abbrev=False)
    p.add_argument("--elevated", action="store_true")         # marker: this copy was started through UAC (no loops)
    p.add_argument("--limited", action="store_true")          # read-only backend (UAC declined) / demo screenshots
    p.add_argument("--launcher", default="")                  # which .bat started us (for the report)
    p.add_argument("--data-dir", dest="data_dir", default="")
    p.add_argument("--tools-dir", dest="tools_dir", default="")
    p.add_argument("--handoff", type=int, default=0)          # pid of the limited backend we replace
    p.add_argument("--launcher-user", dest="launcher_user", default="")
    try:
        a, _unknown = p.parse_known_args(argv)
    except (ValueError, SystemExit):                           # a malformed value must never kill the launcher
        a, _unknown = p.parse_known_args([])
    return a


LAUNCH_ARGS = launch_parse_args(sys.argv[1:] if __name__ == "__main__" else [])

try:
    LAUNCH_SCRIPT = os.path.abspath(__file__)
except NameError:
    LAUNCH_SCRIPT = os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0] else "volt.py")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def launch_is_admin():
    g = globals().get("ADMIN")
    if g is not None:
        return bool(g)
    fn = globals().get("is_admin")
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            pass
    if IS_WIN:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return bool(DEMO)


def launch_user_hash():
    """Short hash of the profile folder: tells if UAC elevated into a DIFFERENT account (over-the-shoulder)."""
    prof = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return hashlib.sha1(os.path.normcase(prof).encode("utf-8", "replace")).hexdigest()[:12]


def launch_python_cmd():
    """[python, flags..., volt.py] the way we were started (keeps -I when the .bat used it)."""
    flags = ["-I"] if getattr(sys.flags, "isolated", 0) else []
    return [sys.executable] + flags + [LAUNCH_SCRIPT]


def launch_passthrough_args(serve=False):
    """Config forwarded to a relaunched copy as ARGUMENTS (UAC drops the environment)."""
    out = []
    if ARGS.demo or DEMO:
        out.append("--demo")
    if ARGS.dry_run:
        out.append("--dry-run")
    if ARGS.lang:
        out += ["--lang", ARGS.lang]
    if serve and ARGS.port:
        out += ["--port", str(int(ARGS.port))]
    if ARGS.yes:
        out.append("--yes")
    if os.environ.get("VOLT_DATA_DIR"):
        out += ["--data-dir", DATA_DIR]
    if os.environ.get("VOLT_TOOLS_DIR"):
        out += ["--tools-dir", TOOLS_DIR]
    if LAUNCH_ARGS.launcher:
        out += ["--launcher", LAUNCH_ARGS.launcher]
    out += ["--launcher-user", launch_user_hash()]
    return out


def launch_browser_allowed():
    if ARGS.no_browser or os.environ.get("VOLT_NO_BROWSER"):
        return False
    return IS_WIN or sys.platform == "darwin" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


# ---------------------------------------------------------------------------
# Windows API (ctypes, fixed-width types, explicit argtypes so 64-bit handles are never truncated)
# ---------------------------------------------------------------------------

class _LaunchSEI(ctypes.Structure):          # SHELLEXECUTEINFOW (112 bytes on x64)
    _fields_ = [("cbSize", ctypes.c_uint32), ("fMask", ctypes.c_uint32), ("hwnd", ctypes.c_void_p),
                ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int32), ("hInstApp", ctypes.c_void_p),
                ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                ("dwHotKey", ctypes.c_uint32), ("hIconOrMonitor", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]


class _LaunchSI(ctypes.Structure):           # STARTUPINFOW (104 bytes on x64)
    _fields_ = [("cb", ctypes.c_uint32), ("lpReserved", ctypes.c_wchar_p), ("lpDesktop", ctypes.c_wchar_p),
                ("lpTitle", ctypes.c_wchar_p), ("dwX", ctypes.c_uint32), ("dwY", ctypes.c_uint32),
                ("dwXSize", ctypes.c_uint32), ("dwYSize", ctypes.c_uint32), ("dwXCountChars", ctypes.c_uint32),
                ("dwYCountChars", ctypes.c_uint32), ("dwFillAttribute", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("wShowWindow", ctypes.c_uint16), ("cbReserved2", ctypes.c_uint16),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", ctypes.c_void_p), ("hStdOutput", ctypes.c_void_p),
                ("hStdError", ctypes.c_void_p)]


class _LaunchPI(ctypes.Structure):           # PROCESS_INFORMATION (24 bytes on x64)
    _fields_ = [("hProcess", ctypes.c_void_p), ("hThread", ctypes.c_void_p), ("dwProcessId", ctypes.c_uint32),
                ("dwThreadId", ctypes.c_uint32)]


class _LaunchLUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _LaunchTokenPriv(ctypes.Structure):    # TOKEN_PRIVILEGES with one entry (16 bytes; LUID at offset 4)
    _fields_ = [("PrivilegeCount", ctypes.c_uint32), ("Luid", _LaunchLUID), ("Attributes", ctypes.c_uint32)]


_LAUNCH_W32 = {}


def _launch_w32():
    """kernel32/advapi32/user32/shell32 with prototypes. Windows only."""
    if _LAUNCH_W32:
        return _LAUNCH_W32
    V, U32, I32, P = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32, ctypes.POINTER
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    a32 = ctypes.WinDLL("advapi32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    sh = ctypes.WinDLL("shell32", use_last_error=True)
    protos = [
        (k32.OpenProcess, [U32, I32, U32], V), (k32.CloseHandle, [V], I32),
        (k32.CreateMutexW, [V, I32, ctypes.c_wchar_p], V), (k32.OpenMutexW, [U32, I32, ctypes.c_wchar_p], V),
        (k32.WaitForSingleObject, [V, U32], U32), (k32.GetExitCodeProcess, [V, P(U32)], I32),
        (k32.GetCurrentProcess, [], V), (k32.GetProcessId, [V], U32),
        (u32.GetShellWindow, [], V), (u32.GetWindowThreadProcessId, [V, P(U32)], U32),
        (u32.AllowSetForegroundWindow, [U32], I32),
        (a32.OpenProcessToken, [V, U32, P(V)], I32),
        (a32.DuplicateTokenEx, [V, U32, V, I32, I32, P(V)], I32),
        (a32.GetTokenInformation, [V, I32, V, U32, P(U32)], I32),
        (a32.CreateProcessWithTokenW, [V, U32, ctypes.c_wchar_p, V, U32, V, ctypes.c_wchar_p, P(_LaunchSI),
                                       P(_LaunchPI)], I32),
        (a32.LookupPrivilegeValueW, [ctypes.c_wchar_p, ctypes.c_wchar_p, P(_LaunchLUID)], I32),
        (a32.AdjustTokenPrivileges, [V, I32, P(_LaunchTokenPriv), U32, V, V], I32),
        (sh.ShellExecuteExW, [P(_LaunchSEI)], I32),
    ]
    for fn, args, res in protos:
        fn.argtypes = args
        fn.restype = res
    _LAUNCH_W32.update(k32=k32, a32=a32, u32=u32, sh=sh)
    return _LAUNCH_W32


def launch_close_handle(h):
    if IS_WIN and h:
        try:
            _launch_w32()["k32"].CloseHandle(h)
        except Exception:
            pass


def launch_proc_state(h):
    """(alive, exit_code) for a process handle from ShellExecuteEx; (None, None) when unknown."""
    if not IS_WIN or not h:
        return None, None
    try:
        k32 = _launch_w32()["k32"]
        if k32.WaitForSingleObject(h, 0) == 0x102:           # WAIT_TIMEOUT
            return True, None
        code = ctypes.c_uint32(0)
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        return False, int(code.value)
    except Exception:
        return None, None


def launch_elevate(args, show=_LAUNCH_SW_HIDE):
    """Start `python volt.py <args> --elevated` through UAC. Returns {ok, declined, code, process (handle)}."""
    if not IS_WIN:
        return {"ok": False, "declined": False, "code": "not_windows", "process": None}
    cmd = launch_python_cmd()
    argv = list(args)
    if "--elevated" not in argv:
        argv.append("--elevated")
    params = subprocess.list2cmdline(cmd[1:] + argv)
    try:
        w = _launch_w32()
        sei = _LaunchSEI()
        sei.cbSize = ctypes.sizeof(_LaunchSEI)
        sei.fMask = _LAUNCH_SEE_MASK_NOCLOSEPROCESS | _LAUNCH_SEE_MASK_NOASYNC
        sei.lpVerb = "runas"
        sei.lpFile = cmd[0]
        sei.lpParameters = params
        sei.lpDirectory = BASE_DIR                 # otherwise the elevated child starts in System32
        sei.nShow = int(show)
        ok = w["sh"].ShellExecuteExW(ctypes.byref(sei))
        if not ok:
            err = ctypes.get_last_error()
            log("elevation not granted (ShellExecuteExW error %s)" % err, level="warn")
            return {"ok": False, "declined": err == _LAUNCH_ERROR_CANCELLED, "code": err, "process": None}
        log("elevated copy started: %s" % " ".join(argv[:3]))
        return {"ok": True, "declined": False, "code": 0, "process": sei.hProcess}
    except Exception as e:
        log_exc("launch_elevate")
        return {"ok": False, "declined": False, "code": str(e), "process": None}


def _launch_enable_privileges(names):
    w = _launch_w32()
    tok = ctypes.c_void_p()
    if not w["a32"].OpenProcessToken(w["k32"].GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(tok)):
        return
    try:
        for n in names:
            tp = _LaunchTokenPriv()
            tp.PrivilegeCount = 1
            tp.Attributes = 0x00000002                         # SE_PRIVILEGE_ENABLED
            if w["a32"].LookupPrivilegeValueW(None, n, ctypes.byref(tp.Luid)):
                w["a32"].AdjustTokenPrivileges(tok, 0, ctypes.byref(tp), 0, None, None)
    finally:
        w["k32"].CloseHandle(tok)


def launch_run_deelevated(cmd, cwd=None):
    """Chromium's base::win::RunDeElevated in ctypes: duplicate the desktop shell's (explorer.exe) token and
    CreateProcessWithTokenW with it. cmd is an argv list or a full command line string. Returns the PID. Raises
    OSError on failure. Windows only."""
    w = _launch_w32()
    k32, a32, u32 = w["k32"], w["a32"], w["u32"]
    hwnd = u32.GetShellWindow()
    pid = ctypes.c_uint32(0)
    if not hwnd or not u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
        raise OSError("no desktop shell window (Explorer not running)")
    hproc = k32.OpenProcess(0x1000, 0, pid.value)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not hproc:
        raise ctypes.WinError(ctypes.get_last_error())
    tok, dup = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        _launch_enable_privileges(("SeImpersonatePrivilege", "SeIncreaseQuotaPrivilege"))
        if not a32.OpenProcessToken(hproc, 0x0002, ctypes.byref(tok)):           # TOKEN_DUPLICATE
            raise ctypes.WinError(ctypes.get_last_error())
        # TOKEN_QUERY | ASSIGN_PRIMARY | DUPLICATE | ADJUST_DEFAULT | ADJUST_SESSIONID; SecurityImpersonation; Primary
        if not a32.DuplicateTokenEx(tok, 0x0008 | 0x0001 | 0x0002 | 0x0080 | 0x0100, None, 2, 1, ctypes.byref(dup)):
            raise ctypes.WinError(ctypes.get_last_error())
        elev, ret = ctypes.c_uint32(0), ctypes.c_uint32(0)
        if a32.GetTokenInformation(dup, 20, ctypes.byref(elev), 4, ctypes.byref(ret)) and elev.value:  # TokenElevation
            raise OSError("Explorer is elevated; refusing to start the browser elevated")
        si, pi = _LaunchSI(), _LaunchPI()
        si.cb = ctypes.sizeof(_LaunchSI)
        if isinstance(cmd, str):
            line, app_name = cmd, None             # the module name is parsed from the command line
        else:
            line, app_name = subprocess.list2cmdline(cmd), cmd[0]
        buf = ctypes.create_unicode_buffer(line)
        if not a32.CreateProcessWithTokenW(dup, 0, app_name, ctypes.cast(buf, ctypes.c_void_p), 0, None, cwd,
                                           ctypes.byref(si), ctypes.byref(pi)):
            raise ctypes.WinError(ctypes.get_last_error())
        u32.AllowSetForegroundWindow(pi.dwProcessId)
        k32.CloseHandle(pi.hThread)
        k32.CloseHandle(pi.hProcess)
        return int(pi.dwProcessId)
    finally:
        for h in (dup, tok):
            if h:
                k32.CloseHandle(h)
        k32.CloseHandle(hproc)


def launch_unelevated(cmdline, cwd=None):
    """Start a command line (string or argv list, never through cmd.exe) as the normal desktop user, even when VOLT
    is elevated. True when started. Used by 15_probes/55_cleaner for per-user (HKCU) uninstallers."""
    if not IS_WIN or DRY_RUN:
        log("launch_unelevated simulated: %s" % anonymize_path(str(cmdline))[:200])
        return False
    return bool(launch_spawn_unelevated(cmdline, cwd).get("ok"))


def launch_popen_detached(cmd, cwd=None):
    """Popen for GUI programs that must outlive us: leave an IDE terminal's job object when allowed (closing a VS
    Code terminal kills its job), else start normally. Raises OSError like Popen."""
    kw = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
              close_fds=True)
    if IS_WIN:
        try:
            return subprocess.Popen(cmd, creationflags=_LAUNCH_CREATE_BREAKAWAY_FROM_JOB, **kw)
        except OSError:
            pass                                               # the job forbids breakaway
    return subprocess.Popen(cmd, **kw)


def launch_spawn_unelevated(cmd, cwd=None):
    """Start a GUI program (explorer, browser) as the normal desktop user even when VOLT is elevated."""
    if not IS_WIN:
        return {"ok": False, "method": "not_windows"}
    if launch_is_admin():
        try:
            return {"ok": True, "method": "deelevated", "pid": launch_run_deelevated(cmd, cwd)}
        except Exception as e:
            log("run_deelevated failed (%s); starting directly" % e, level="warn")
    try:
        p = launch_popen_detached(cmd, cwd)
        return {"ok": True, "method": "direct", "pid": p.pid}
    except OSError as e:
        return {"ok": False, "method": "direct", "error": str(e)}


# ---------------------------------------------------------------------------
# Single instance (named mutex; the kernel releases it even if VOLT crashes)
# ---------------------------------------------------------------------------

def launch_mutex_name():
    h = hashlib.sha1(os.path.normcase(os.path.abspath(DATA_DIR)).encode("utf-8", "replace")).hexdigest()[:16]
    return "Local\\VOLT-" + h


def launch_mutex_acquire():
    """(handle, already_running). ERROR_ACCESS_DENIED (5) means the ELEVATED backend owns it: also 'running'."""
    if not IS_WIN:
        return None, False
    try:
        k32 = _launch_w32()["k32"]
        h = k32.CreateMutexW(None, 0, launch_mutex_name())
        err = ctypes.get_last_error()
        if not h:
            return None, err == 5
        if err == 183:                                      # ERROR_ALREADY_EXISTS
            k32.CloseHandle(h)
            return None, True
        return h, False
    except Exception:
        log_exc("mutex")
        return None, False


def launch_mutex_release(h):
    launch_close_handle(h)


def launch_mutex_exists():
    if not IS_WIN:
        return False
    try:
        k32 = _launch_w32()["k32"]
        h = k32.OpenMutexW(_LAUNCH_SYNCHRONIZE, 0, launch_mutex_name())
        err = ctypes.get_last_error()
        if h:
            k32.CloseHandle(h)
            return True
        return err == 5
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Talking to a running backend (plain http.client: no proxy settings can interfere)
# ---------------------------------------------------------------------------

def launch_http(port, method, path, body=None, headers=None, timeout=3.0):
    conn = _launch_http.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
    try:
        data = json.dumps(body).encode("utf-8") if body is not None else (b"" if method == "POST" else None)
        h = {"Host": "127.0.0.1:%d" % int(port)}
        if data is not None:
            h["Content-Type"] = "application/json"
            h["Content-Length"] = str(len(data))
        h.update(headers or {})
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            return r.status, None
    finally:
        conn.close()


def launch_ping(port, timeout=1.5):
    try:
        st, obj = launch_http(port, "GET", "/api/ping", timeout=timeout)
        return obj if st == 200 and isinstance(obj, dict) and obj.get("app") == APP_NAME else None
    except (OSError, ValueError, _launch_http.HTTPException):
        return None


def launch_existing_session():
    s = read_json(SESSION_FILE, None)
    if not isinstance(s, dict) or not s.get("port") or not s.get("token"):
        return None
    p = launch_ping(s["port"])
    if p and p.get("pid") == s.get("pid"):
        return s
    return None


def launch_wait_session(t_min, timeout=LAUNCH_SESSION_WAIT_S, proc=None, exclude_pid=None):
    """Wait for a session.json written after t_min by a live backend (ping ok). None on timeout or if the started
    process died first."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = read_json(SESSION_FILE, None)
        if isinstance(s, dict) and s.get("port") and (s.get("started_ts") or 0) >= t_min - 2 \
                and s.get("pid") != exclude_pid:
            p = launch_ping(s["port"])
            if p and p.get("pid") == s.get("pid"):
                return s
        alive, code = launch_proc_state(proc)
        if alive is False:
            log("backend process exited early with code %s" % code, level="error")
            s = read_json(SESSION_FILE, None)            # it may have found another live backend and exited 0
            if code == 0 and isinstance(s, dict) and s.get("port") and launch_ping(s["port"]):
                return s
            return None
        time.sleep(0.25)
    return None


def launch_request_key(sess, kind="ui", query=None):
    try:
        st, obj = launch_http(sess["port"], "POST", "/api/window_key", {"kind": kind, "query": query or {}},
                              headers={"X-Volt-Launcher": sess.get("token", "")})
        if st == 200 and isinstance(obj, dict) and obj.get("url"):
            return obj["url"]
        log("window key refused: HTTP %s" % st, level="warn")
    except (OSError, ValueError, _launch_http.HTTPException) as e:
        log("window key request failed: %s" % e, level="warn")
    return None


def launch_open_for_session(sess, kind="ui", query=None):
    url = launch_request_key(sess, kind, query)
    if not url:
        return {"ok": False, "error": "no window key"}
    return launch_open_window(url, kind)


# ---------------------------------------------------------------------------
# Browser window
# ---------------------------------------------------------------------------

def launch_find_browsers():
    """[(name, exe)] in preference order: Edge, Chrome. App Paths first (what ShellExecute uses), then known dirs."""
    out = []
    if not IS_WIN or winreg is None:
        return out
    for name, exe in (("edge", "msedge.exe"), ("chrome", "chrome.exe")):
        found = None
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (0, winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe, 0,
                                        winreg.KEY_READ | view) as k:
                        v = str(winreg.QueryValueEx(k, "")[0]).strip().strip('"')
                        v = os.path.expandvars(v)
                        if os.path.isfile(v):
                            found = v
                except OSError:
                    pass
                if found:
                    break
            if found:
                break
        if not found:
            sub = r"Microsoft\Edge\Application\msedge.exe" if name == "edge" else r"Google\Chrome\Application\chrome.exe"
            for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                base = os.environ.get(env)
                if base and os.path.isfile(os.path.join(base, sub)):
                    found = os.path.join(base, sub)
                    break
        if found:
            out.append((name, found))
    return out


def launch_window_cmd(exe, url, kind="ui"):
    """Chromium switches (names checked in Chromium 153 source by S8). Each window kind has its own profile, so it
    gets its own browser process and its flags apply even when Edge is already open."""
    w, h = LAUNCH_WINDOW_SIZE.get(kind, LAUNCH_WINDOW_SIZE["ui"])
    prof = os.path.join(PATHS["browser"], kind)
    cmd = [exe, "--app=" + url, "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
           "--window-size=%d,%d" % (w, h), "--disable-renderer-backgrounding",
           "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows"]
    if kind == "gpu":
        cmd += ["--force-high-performance-gpu", "--disable-frame-rate-limit", "--disable-gpu-vsync"]
    return cmd


def launch_open_window(url, kind="ui"):
    """Open url in an Edge --app window (Chrome, then the default browser as fallbacks), never elevated.
    Returns {ok, method, browser, pid}."""
    res = {"ok": False, "method": None, "browser": None, "pid": None}
    if not launch_browser_allowed():
        res["method"] = "disabled"
        return res
    if not IS_WIN:
        try:
            res.update(ok=bool(webbrowser.open(url)), method="webbrowser")
        except Exception as e:
            res["error"] = str(e)
        return res
    admin = launch_is_admin()
    for name, exe in launch_find_browsers():
        cmd = launch_window_cmd(exe, url, kind)
        if admin:
            try:
                pid = launch_run_deelevated(cmd, cwd=os.path.dirname(exe))
                res.update(ok=True, method="deelevated", browser=name, pid=pid)
                return res
            except Exception as e:
                log("run_deelevated(%s) failed: %s; launching directly (Edge de-elevates itself)" % (name, e),
                    level="warn")
        try:
            p = launch_popen_detached(cmd, os.path.dirname(exe))
            res.update(ok=True, method="direct", browser=name, pid=p.pid)
            return res
        except OSError as e:
            log("could not start %s: %s" % (name, e), level="warn")
    explorer = sys_exe("explorer")  # absolute path from GetSystemDirectoryW, not the SystemRoot env var
    if admin:
        r = launch_spawn_unelevated([explorer, url])
        if r.get("ok"):
            res.update(ok=True, method="default_browser", browser="default", pid=r.get("pid"))
            return res
    else:
        try:
            os.startfile(url)
            res.update(ok=True, method="default_browser", browser="default")
            return res
        except Exception as e:
            log("default browser failed: %s" % e, level="warn")
    log("no browser could be opened for VOLT", level="error")
    return res


def launch_open_app_window(kind="gpu", query=None):
    """For other modules (GPU stress): open another window of the running server. Returns {ok, method, ...}."""
    url = srv_window_url(kind, query)
    if not url:
        return {"ok": False, "error": "server not running"}
    res = launch_open_window(url, kind)
    if not res.get("ok"):
        res["simulated"] = DRY_RUN
    return res


# ---------------------------------------------------------------------------
# Backend processes
# ---------------------------------------------------------------------------

def launch_spawn_backend(args):
    """Start a hidden, detached, NON-elevated backend (limited mode). Returns the Popen or None."""
    cmd = launch_python_cmd() + list(args)
    kw = dict(cwd=BASE_DIR, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
              close_fds=True)
    if IS_WIN:
        base = CREATE_NO_WINDOW | _LAUNCH_CREATE_NEW_PROCESS_GROUP
        for flags in (base | _LAUNCH_CREATE_BREAKAWAY_FROM_JOB, base):   # IDE terminals may forbid breakaway
            try:
                return subprocess.Popen(cmd, creationflags=flags, **kw)
            except OSError as e:
                log("spawn backend (flags 0x%x) failed: %s" % (flags, e), level="warn")
        return None
    try:
        return subprocess.Popen(cmd, start_new_session=True, **kw)
    except OSError as e:
        log("spawn backend failed: %s" % e, level="warn")
        return None


def launch_install_stop_handlers(app):
    """Console close / logoff / Ctrl+C -> clean shutdown (CTRL_CLOSE gives about 5 s). atexit as a last resort."""
    import atexit
    atexit.register(lambda: srv_cleanup(app, "process exit"))
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGBREAK"):
            sig = getattr(signal, name, None)
            if sig is not None:
                try:
                    signal.signal(sig, lambda s, f: app.request_shutdown("signal %s" % s))
                except (ValueError, OSError):
                    pass
    if not IS_WIN:
        return
    try:
        handler_type = ctypes.WINFUNCTYPE(ctypes.c_int32, ctypes.c_uint32)

        def handler(ev):
            app.request_shutdown("console event %d" % ev)
            if ev in (2, 5, 6):                       # CLOSE, LOGOFF, SHUTDOWN: the process dies when we return
                app.cleaned.wait(4.5)
            return 1
        cb = handler_type(handler)
        app._ctrl_handler = cb                        # keep a reference: a collected callback would crash
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetConsoleCtrlHandler.argtypes = [handler_type, ctypes.c_int32]
        k32.SetConsoleCtrlHandler.restype = ctypes.c_int32
        k32.SetConsoleCtrlHandler(cb, 1)
    except Exception:
        log_exc("SetConsoleCtrlHandler")


def _launch_msg(en, pt):
    try:
        print(L(en, pt)[settings_get("lang", "pt")])
    except Exception:
        pass


def launch_main():
    """Default entry (no flags): reuse a live backend, else start one elevated (or limited), open the window."""
    t0 = time.time()
    sess = launch_existing_session()
    if sess:
        if launch_open_for_session(sess).get("ok"):
            _launch_msg("VOLT is already running: opened another window.", "O VOLT já estava aberto: abri outra janela.")
            return 0
    elif launch_mutex_exists():                       # a backend is starting or stopping right now
        sess = launch_wait_session(0, timeout=15)
        if sess and launch_open_for_session(sess).get("ok"):
            return 0
        for _ in range(40):
            if not launch_mutex_exists():
                break
            time.sleep(0.25)
    admin = launch_is_admin()
    need_uac = IS_WIN and not DEMO and not ARGS.no_elevate and not admin and not LAUNCH_ARGS.elevated
    if not need_uac:
        return srv_serve_main(limited=False, open_window=launch_browser_allowed())
    _launch_msg("Asking Windows for Administrator (one UAC prompt)...",
                "Pedindo permissão de administrador ao Windows (uma janela do UAC)...")
    res = launch_elevate(["--serve"] + launch_passthrough_args(serve=True), show=_LAUNCH_SW_HIDE)
    if res.get("ok"):
        sess = launch_wait_session(t0, proc=res.get("process"))
        launch_close_handle(res.get("process"))
        if sess:
            out = launch_open_for_session(sess)
            if out.get("ok"):
                return 0
            _launch_msg("VOLT is running but no browser window could be opened. Install or repair Microsoft Edge.",
                        "O VOLT está rodando, mas não consegui abrir a janela. Instale ou repare o Microsoft Edge.")
            return 1
        _launch_msg("The VOLT backend did not answer. Details in volt_data\\logs\\volt.log",
                    "O VOLT não respondeu. Detalhes em volt_data\\logs\\volt.log")
        return 1
    if res.get("declined"):
        _launch_msg("No Administrator: opening in LIMITED mode (read-only, nothing will be changed).",
                    "Sem administrador: abrindo em MODO LIMITADO (só leitura, nada será alterado).")
    else:
        _launch_msg("Could not ask for Administrator (code %s): opening in limited mode." % res.get("code"),
                    "Não consegui pedir administrador (código %s): abrindo em modo limitado." % res.get("code"))
    p = launch_spawn_backend(["--serve", "--limited"] + launch_passthrough_args(serve=True))
    if p is not None:
        sess = launch_wait_session(t0, timeout=30)
        if sess and launch_open_for_session(sess).get("ok"):
            return 0
        if p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass
    return srv_serve_main(limited=True, open_window=True)


