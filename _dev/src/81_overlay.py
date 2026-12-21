# ===========================================================================
# MODULE 81_overlay.py
# ===========================================================================
# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# 81_overlay: in-game overlay (FPS, 1% low, frame time graph, GPU/CPU/RAM...) as a SEPARATE tiny process.
#  - Config: volt_data/overlay.json (validated and clamped here, never trusted from the page).
#  - Runtime: OVERLAY_RUNTIME_SRC (below) is written to volt_data/runtime/volt_overlay.py and started as
#    `python -I volt_overlay.py volt_data/runtime/overlay_run.json`, detached (it outlives the VOLT window).
#    Win32 layered + topmost + click-through + no-activate tool window, drawn with GDI. No injection into games.
#  - Control: named event Local\VOLT_Overlay_Stop + a stop file; live config = the runtime re-reads overlay_run.json
#    when its mtime changes; commands (session start/stop, show/hide) through overlay_cmd.json.
#  - Status: the runtime writes overlay_status.json every 2 s (pid, RSS, CPU %, sensors, last sample).
#  - OVERLAY_LAYOUT_SPEC is the ONE layout spec: the runtime draws with it, GET /api/overlay/config returns it
#    ("spec") with the computed boxes ("layout") so the page preview is pixel-faithful.
# ---------------------------------------------------------------------------

OVERLAY_ITEM_IDS = ("fps", "fps_1low", "frametime", "gpu_util", "gpu_temp", "gpu_clock", "gpu_mem_clock", "gpu_power",
                    "vram", "cpu_util", "cpu_temp", "cpu_clock", "ram", "latency", "time", "battery")

OVERLAY_LAYOUT_SPEC = {
    "version": 1,
    # GDI face for the runtime, CSS stack for the preview (Consolas / Segoe UI exist on every Windows 10/11)
    "font": {"mono": {"gdi": "Consolas", "css": "Consolas, 'Cascadia Mono', 'DejaVu Sans Mono', monospace"},
             "sans": {"gdi": "Segoe UI", "css": "'Segoe UI', 'Segoe UI Variable', Arial, sans-serif"}},
    "char_em": {"mono": 0.55, "sans": 0.56},       # average advance per char (em), used only to size horizontal cells
    # px at scale 1 = CSS font-size = GDI CreateFont(-px). tracking = extra px after each char (letter-spacing).
    "text": {"value": {"px": 15, "weight": 700}, "label": {"px": 10, "weight": 600, "tracking": 1},
             "unit": {"px": 10, "weight": 400}, "hero": {"px": 30, "weight": 700},
             "hero_unit": {"px": 10, "weight": 600, "tracking": 2}, "mini_label": {"px": 9, "weight": 600, "tracking": 1},
             "mini_value": {"px": 13, "weight": 700}},
    "valign": "middle",                            # text is vertically centered in its box (DT_VCENTER)
    "pad": 10, "row_h": 20, "gap": 4, "col_gap": 14, "radius": 8, "margin": 16,
    "low_window_s": 10,                            # 1% low = 1000 / p99 frame time of the last 10 s
    "layouts": {
        "vertical": {"label_w": 58, "value_w": 52, "unit_w": 30},
        "compact": {"label_w": 44, "value_w": 42, "unit_w": 26, "hero_value_w": 92, "hero_value_h": 34, "hero_h": 48,
                    "hero_gap": 6, "side_top": 4, "side_label_w": 44, "side_unit_w": 22, "side_row_h": 20},
        "horizontal": {"cell_gap": 14, "label_gap": 5, "unit_gap": 2, "graph_w": 120},
    },
    "graph": {"gap_top": 6, "fill_alpha": 0.22, "grid_alpha": 0.10, "line_px": 1},
    # colors by theme; "accent" is the default when the config has none. panel=False: no background (minimal).
    "themes": {
        "volt": {"bg": "#0A0B0D", "border": "#FFFFFF", "border_alpha": 0.10, "label": "#86847C", "value": "#ECEAE3",
                 "unit": "#6B6963", "warn": "#FF8F3A", "bad": "#FF5466", "grid": "#FFFFFF", "shadow": "#000000",
                 "accent": "#FFD91A", "accent_on": True, "panel": True, "shadow_on": False},
        "mono": {"bg": "#000000", "border": "#FFFFFF", "border_alpha": 0.14, "label": "#9A9A9A", "value": "#FFFFFF",
                 "unit": "#7A7A7A", "warn": "#FFD166", "bad": "#FF6B6B", "grid": "#FFFFFF", "shadow": "#000000",
                 "graph": "#FFFFFF", "accent": "#FFFFFF", "accent_on": False, "panel": True, "shadow_on": False},
        "minimal": {"bg": "#000000", "border": "#000000", "border_alpha": 0.0, "label": "#D5DAE3", "value": "#FFFFFF",
                    "unit": "#D5DAE3", "warn": "#FF8F3A", "bad": "#FF5466", "grid": "#FFFFFF", "shadow": "#000000",
                    "accent": "#FFD91A", "accent_on": True, "panel": False, "shadow_on": True},
    },
    # per item: label (PT/EN), unit, number format, warn/bad thresholds (dir "down" = low is bad), color role,
    # chars = widest expected value (horizontal layout sizing)
    "items": {
        "fps": {"label": {"en": "FPS", "pt": "FPS"}, "unit": "FPS", "fmt": "int", "role": "accent", "chars": 3},
        "fps_1low": {"label": {"en": "1% LOW", "pt": "1% LOW"}, "unit": "", "fmt": "int", "chars": 3},
        "frametime": {"label": {"en": "FRAME", "pt": "FRAME"}, "unit": "ms", "fmt": "1f", "chars": 4},
        "gpu_util": {"label": {"en": "GPU", "pt": "GPU"}, "unit": "%", "fmt": "int", "chars": 3},
        "gpu_temp": {"label": {"en": "GPU", "pt": "GPU"}, "unit": "\u00b0C", "fmt": "int", "warn": 83, "bad": 87, "chars": 3},
        "gpu_clock": {"label": {"en": "GPU CLK", "pt": "GPU CLK"}, "unit": "MHz", "fmt": "int", "chars": 4},
        "gpu_mem_clock": {"label": {"en": "MEM CLK", "pt": "MEM CLK"}, "unit": "MHz", "fmt": "int", "chars": 4},
        "gpu_power": {"label": {"en": "GPU PWR", "pt": "GPU PWR"}, "unit": "W", "fmt": "int", "chars": 3},
        "vram": {"label": {"en": "VRAM", "pt": "VRAM"}, "unit": "GB", "fmt": "1f", "warn": 7.4, "bad": 7.8, "chars": 4},
        "cpu_util": {"label": {"en": "CPU", "pt": "CPU"}, "unit": "%", "fmt": "int", "chars": 3},
        "cpu_temp": {"label": {"en": "CPU", "pt": "CPU"}, "unit": "\u00b0C", "fmt": "int", "warn": 90, "bad": 95, "chars": 3},
        "cpu_clock": {"label": {"en": "CPU CLK", "pt": "CPU CLK"}, "unit": "MHz", "fmt": "int", "chars": 4},
        "ram": {"label": {"en": "RAM", "pt": "RAM"}, "unit": "GB", "fmt": "1f", "warn": 34.0, "bad": 37.5, "chars": 4},
        "latency": {"label": {"en": "LATENCY", "pt": "LATÊNCIA"}, "unit": "ms", "fmt": "1f", "warn": 25, "bad": 40, "chars": 4},
        "time": {"label": {"en": "TIME", "pt": "HORA"}, "unit": "", "fmt": "text", "chars": 5},
        "battery": {"label": {"en": "BAT", "pt": "BAT"}, "unit": "%", "fmt": "int", "dir": "down", "warn": 25, "bad": 12,
                    "chars": 3},
    },
}

OVERLAY_DEFAULT_ON = ("fps", "fps_1low", "frametime", "gpu_temp", "gpu_util", "cpu_temp", "cpu_util", "vram")
OVERLAY_DEFAULTS = {
    "enabled": False, "position": "tl", "x": 24, "y": 24, "scale": 1.0, "opacity": 1.0, "bg_opacity": 0.62,
    "theme": "volt", "accent": "#FFD91A", "font": "mono", "layout": "compact",
    "items": [{"id": i, "on": i in OVERLAY_DEFAULT_ON, "label": True} for i in
              ("fps", "fps_1low", "frametime", "gpu_temp", "gpu_util", "cpu_temp", "cpu_util", "vram", "ram",
               "gpu_clock", "gpu_power", "cpu_clock", "gpu_mem_clock", "latency", "time", "battery")],
    "graph": {"on": True, "metric": "frametime", "seconds": 10, "height": 34},
    "hotkey": "Ctrl+Shift+F10", "update_ms": 500, "record_session": True,
}

OVERLAY_FILE = os.path.join(DATA_DIR, "overlay.json")
OVERLAY_RT_DIR = os.path.join(DATA_DIR, "runtime")
OVERLAY_PATHS = {
    "script": os.path.join(OVERLAY_RT_DIR, "volt_overlay.py"),
    "run": os.path.join(OVERLAY_RT_DIR, "overlay_run.json"),
    "status": os.path.join(OVERLAY_RT_DIR, "overlay_status.json"),
    "cmd": os.path.join(OVERLAY_RT_DIR, "overlay_cmd.json"),
    "stop": os.path.join(OVERLAY_RT_DIR, "overlay.stop"),
}
OVERLAY_EVENT = "Local\\VOLT_Overlay_Stop"
OVERLAY_MUTEX = "Local\\VOLT_Overlay"
_OV_LOCK = threading.RLock()
_OV = {"ns": None, "demo_running": False, "demo_since": None, "cmd_seq": 0, "proc": None}
_OV_HEX_RX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _ov_rt():
    """The runtime source executed as a module (not as __main__): its layout()/fmt_value()/colors() are the ones the
    real overlay draws with, so the preview boxes come from the same code."""
    with _OV_LOCK:
        if _OV["ns"] is None:
            ns = {"__name__": "volt_overlay_rt"}
            exec(compile(OVERLAY_RUNTIME_SRC, "volt_overlay.py", "exec"), ns)
            _OV["ns"] = ns
        return _OV["ns"]


def overlay_validate(body, base=None):
    """Merge body over base (defaults when None) and clamp every field. Unknown keys are dropped."""
    cur = copy.deepcopy(base if isinstance(base, dict) else OVERLAY_DEFAULTS)
    out = copy.deepcopy(OVERLAY_DEFAULTS)
    for k in out:
        if k in cur:
            out[k] = cur[k]
    b = body if isinstance(body, dict) else {}

    def num(key, lo, hi, cast=float):
        v = safe_float(b.get(key), None) if key in b else safe_float(out.get(key), None)
        if v is None or v != v:
            v = OVERLAY_DEFAULTS[key]
        return cast(clamp(v, lo, hi))

    def pick(key, allowed):
        v = b.get(key, out.get(key))
        return v if v in allowed else (out.get(key) if out.get(key) in allowed else OVERLAY_DEFAULTS[key])
    res = {}
    res["enabled"] = bool(b.get("enabled", out.get("enabled")))
    res["position"] = pick("position", ("tl", "tr", "bl", "br", "custom"))
    res["x"] = num("x", 0, 7680, int)
    res["y"] = num("y", 0, 4320, int)
    res["scale"] = round(num("scale", 0.75, 2.0), 2)
    res["opacity"] = round(num("opacity", 0.2, 1.0), 2)
    res["bg_opacity"] = round(num("bg_opacity", 0.0, 1.0), 2)
    res["theme"] = pick("theme", tuple(OVERLAY_LAYOUT_SPEC["themes"]))
    acc = b.get("accent", out.get("accent"))
    res["accent"] = acc.upper() if isinstance(acc, str) and _OV_HEX_RX.match(acc) else (
        out.get("accent") if isinstance(out.get("accent"), str) and _OV_HEX_RX.match(out["accent"]) else OVERLAY_DEFAULTS["accent"])
    res["font"] = pick("font", ("mono", "sans"))
    res["layout"] = pick("layout", ("vertical", "horizontal", "compact"))
    items_in = b.get("items", out.get("items"))
    seen, items = set(), []
    if isinstance(items_in, list):
        for it in items_in[:64]:
            if not isinstance(it, dict) or it.get("id") not in OVERLAY_ITEM_IDS or it["id"] in seen:
                continue
            seen.add(it["id"])
            items.append({"id": it["id"], "on": bool(it.get("on")), "label": bool(it.get("label", True))})
    for iid in OVERLAY_ITEM_IDS:   # every id always present, unknown order kept stable
        if iid not in seen:
            items.append({"id": iid, "on": False, "label": True})
    res["items"] = items
    g_in = b.get("graph") if isinstance(b.get("graph"), dict) else {}
    g_out = out.get("graph") if isinstance(out.get("graph"), dict) else OVERLAY_DEFAULTS["graph"]
    g = dict(OVERLAY_DEFAULTS["graph"])
    g.update({k: v for k, v in g_out.items() if k in g})
    g.update({k: v for k, v in g_in.items() if k in g})
    res["graph"] = {"on": bool(g.get("on")), "metric": g["metric"] if g.get("metric") in ("frametime", "fps") else "frametime",
                    "seconds": int(clamp(safe_int(g.get("seconds"), 10) or 10, 5, 30)),
                    "height": int(clamp(safe_int(g.get("height"), 34) or 34, 16, 120))}
    hk = _ov_rt()["parse_hotkey"](b.get("hotkey", out.get("hotkey")))
    if hk is None:
        hk = _ov_rt()["parse_hotkey"](out.get("hotkey")) or _ov_rt()["parse_hotkey"](OVERLAY_DEFAULTS["hotkey"])
    res["hotkey"] = hk[2]
    res["update_ms"] = int(round(num("update_ms", 250, 2000) / 50.0) * 50)
    res["record_session"] = bool(b.get("record_session", out.get("record_session", True)))
    return res


def overlay_config_get():
    raw = read_json(OVERLAY_FILE, None)
    return overlay_validate({}, raw if isinstance(raw, dict) else None)


def overlay_config_set(body):
    with _OV_LOCK:
        cfg = overlay_validate(body, overlay_config_get())
        write_json(OVERLAY_FILE, cfg)
    if not DEMO and overlay_runtime_alive():
        _ov_write_run(cfg)   # the runtime picks it up on the mtime change
    return cfg


def overlay_layout(cfg=None, lang=None):
    cfg = cfg or overlay_config_get()
    rt = _ov_rt()
    return rt["layout"](cfg, OVERLAY_LAYOUT_SPEC, lang or settings_get("lang", "pt")), rt["colors"](cfg, OVERLAY_LAYOUT_SPEC)


def overlay_config_payload(cfg=None):
    cfg = cfg or overlay_config_get()
    lay, col = overlay_layout(cfg)
    return {"config": cfg, "spec": OVERLAY_LAYOUT_SPEC, "layout": lay, "colors": col, "defaults": OVERLAY_DEFAULTS,
            "items": list(OVERLAY_ITEM_IDS), "lifetime": L(
                "The overlay is a separate tiny program: it keeps running after you close VOLT. Stop it here or with "
                "the hotkey to hide it.",
                "O overlay é um programa separado e pequeno: continua rodando depois que você fecha o VOLT. Pare aqui "
                "ou esconda com o atalho.")}


# ---------------------------------------------------------------------------
# Runtime process management
# ---------------------------------------------------------------------------

def _ov_presentmon():
    try:
        exe = tools_find("presentmon")
    except Exception:
        exe = None
    v1 = False
    try:
        ver = tools_version("presentmon") if exe else None
        v1 = bool(ver) and str(ver).split(".")[0] == "1"
    except Exception:
        pass
    return exe, v1


def _ov_games():
    out = set(("cs2.exe", "deadlock.exe", "project8.exe", "rocketleague.exe", "acs.exe", "civilizationvi.exe",
               "lethal company.exe", "splitfiction.exe"))
    try:
        for g in games_list() or []:
            if g.get("exe"):
                out.add(os.path.basename(str(g["exe"])).lower())
    except Exception:
        pass
    return sorted(out)


def _ov_write_run(cfg=None):
    cfg = cfg or overlay_config_get()
    exe, v1 = _ov_presentmon()
    sess_dir = globals().get("SESSIONS_DIR") or os.path.join(DATA_DIR, "sessions")
    run = {"config": cfg, "spec": OVERLAY_LAYOUT_SPEC, "lang": settings_get("lang", "pt"), "presentmon": exe,
           "presentmon_v1": v1, "games": _ov_games(), "event": OVERLAY_EVENT, "mutex": OVERLAY_MUTEX,
           "volt_version": APP_VERSION,
           "paths": {"sessions": sess_dir, "status": OVERLAY_PATHS["status"], "cmd": OVERLAY_PATHS["cmd"],
                     "stop": OVERLAY_PATHS["stop"],
                     "oc_state": globals().get("OC_STATE_FILE") or os.path.join(DATA_DIR, "oc_state.json")}}
    _ov_write(OVERLAY_PATHS["run"], run)
    return run


def _ov_write_script():
    os.makedirs(OVERLAY_RT_DIR, exist_ok=True)
    path = OVERLAY_PATHS["script"]
    try:  # always rewritten before a start: a modified copy in the data folder never runs elevated
        with open(path, "r", encoding="utf-8") as f:
            if f.read() == OVERLAY_RUNTIME_SRC:
                return path
    except OSError:
        pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(OVERLAY_RUNTIME_SRC)
    os.replace(tmp, path)
    return path


def _ov_pid_alive(pid):
    if not pid:
        return False
    if not IS_WIN:
        try:
            os.kill(int(pid), 0)
            return True
        except (OSError, ValueError):
            return False
    try:
        h = _pl_fn("kernel32", "OpenProcess", W_HANDLE, [W_DWORD, W_BOOL, W_DWORD])(0x1000, False, int(pid))
        if not h:
            return False
        code = W_DWORD(0)
        ok = _pl_fn("kernel32", "GetExitCodeProcess", W_BOOL, [W_HANDLE, ctypes.c_void_p])(h, ctypes.byref(code))
        _pl_fn("kernel32", "CloseHandle", W_BOOL, [W_HANDLE])(h)
        return bool(ok) and code.value == 259   # STILL_ACTIVE
    except Exception:
        return False


def _ov_status_file():
    for i in range(3):   # the runtime replaces the file every 2 s; a read can land in that instant
        st = read_json(OVERLAY_PATHS["status"], None)
        if isinstance(st, dict) or not os.path.exists(OVERLAY_PATHS["status"]):
            return st if isinstance(st, dict) else None
        time.sleep(0.05)
    return None


def _ov_write(path, obj):
    for i in range(5):   # Windows: os.replace fails while the runtime has the file open for reading
        try:
            write_json(path, obj)
            return
        except PermissionError:
            if i == 4:
                raise
            time.sleep(0.05)


def overlay_runtime_alive(st=None):
    if DEMO:
        return bool(_OV["demo_running"])
    st = st if st is not None else _ov_status_file()
    if not st or not st.get("running"):
        return False
    return time.time() - (safe_float(st.get("t"), 0) or 0) < 7.0 and _ov_pid_alive(st.get("pid"))


def _ov_demo_status():
    run = bool(_OV["demo_running"])
    t = time.time()
    return {"running": run, "pid": 4321 if run else None, "since": _OV["demo_since"] if run else None,
            "rss_mb": round(17.6 + 0.4 * abs(math.sin(t / 20.0)), 1) if run else None,
            "cpu_pct": round(0.22 + 0.08 * abs(math.sin(t / 3.0)), 2) if run else None,
            "presentmon": {"rss_mb": 11.8, "cpu_pct": 0.41} if run else None,
            "fps_source": "presentmon" if run else "none", "target_process": "deadlock.exe" if run else None,
            "sensors": {"gpu": "nvml", "cpu_temp": "hwinfo"}, "visible": run, "admin": True,
            "session": {"id": "s_demo_live", "game": "deadlock.exe", "seconds": int(t - (_OV["demo_since"] or t)),
                        "source": "overlay"} if run else None,
            "hotkey": overlay_config_get()["hotkey"], "notes": [], "demo": True}


def overlay_status():
    if DEMO:
        return _ov_demo_status()
    st = _ov_status_file() or {}
    alive = overlay_runtime_alive(st)
    notes = list(st.get("notes") or []) if alive else []
    if not IS_WIN:
        notes.append(L("The overlay window exists only on Windows.", "A janela do overlay só existe no Windows."))
    if not alive:
        exe, _v1 = _ov_presentmon()
        if not exe:
            notes.append(L("PresentMon was not found: without it the overlay shows sensors but no FPS. Put "
                           "PresentMon-2.6.0-x64.exe in VOLT's tools folder.",
                           "PresentMon não foi encontrado: sem ele o overlay mostra sensores mas não FPS. Coloque o "
                           "PresentMon-2.6.0-x64.exe na pasta tools do VOLT."))
    return {"running": alive, "pid": st.get("pid") if alive else None, "since": st.get("since") if alive else None,
            "rss_mb": st.get("rss_mb") if alive else None, "cpu_pct": st.get("cpu_pct") if alive else None,
            "presentmon": st.get("presentmon") if alive else None,
            "fps_source": st.get("fps_source", "none") if alive else "none",
            "target_process": st.get("target_process") if alive else None,
            "sensors": st.get("sensors") or {"gpu": "none", "cpu_temp": "none"},
            "visible": bool(st.get("visible")) if alive else False, "admin": st.get("admin"),
            "session": st.get("session") if alive else None, "hotkey": overlay_config_get()["hotkey"],
            "notes": notes, "errors": st.get("errors") or [], "demo": False}


def overlay_start():
    cfg = overlay_config_get()
    if not cfg["enabled"]:
        cfg["enabled"] = True
        write_json(OVERLAY_FILE, cfg)
    if DEMO:
        with _OV_LOCK:
            if not _OV["demo_running"]:
                _OV["demo_running"], _OV["demo_since"] = True, time.time()
        emit("overlay", overlay_status())
        return overlay_status()
    if not IS_WIN:
        raise ApiError(400, L("The overlay window exists only on Windows.", "A janela do overlay só existe no Windows."))
    _ov_write_run(cfg)
    if overlay_runtime_alive():
        overlay_send_cmd("show")
        return overlay_status()
    script = _ov_write_script()
    try:
        os.remove(OVERLAY_PATHS["stop"])
    except OSError:
        pass
    cmd = [sys.executable, "-I", script, OVERLAY_PATHS["run"]]
    base = CREATE_NO_WINDOW | 0x00000200          # CREATE_NEW_PROCESS_GROUP: outlives the VOLT window
    proc, last = None, ""
    for flags in (base | 0x01000000, base):       # CREATE_BREAKAWAY_FROM_JOB first (the launcher may use a job)
        try:
            proc = subprocess.Popen(cmd, creationflags=flags, close_fds=True, cwd=OVERLAY_RT_DIR,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            break
        except OSError as e:
            last = str(e)
    if proc is None:
        raise ApiError(500, L("The overlay could not start.", "O overlay não conseguiu iniciar."), detail=last)
    _OV["proc"] = proc
    deadline = time.time() + 6.0
    while time.time() < deadline:
        st = _ov_status_file()
        if st and st.get("pid") == proc.pid and st.get("running"):
            break
        if proc.poll() is not None:
            raise ApiError(500, L("The overlay closed right after starting (another copy may be running).",
                                  "O overlay fechou logo depois de iniciar (outra cópia pode estar rodando)."),
                           detail="exit code %s" % proc.returncode)
        time.sleep(0.15)
    log("overlay started (pid %s)" % proc.pid)
    st = overlay_status()
    emit("overlay", st)
    return st


def _ov_signal_stop():
    try:
        with open(OVERLAY_PATHS["stop"], "w", encoding="utf-8") as f:
            f.write(now_iso())
    except OSError:
        pass
    if IS_WIN:
        try:
            h = _pl_fn("kernel32", "OpenEventW", W_HANDLE, [W_DWORD, W_BOOL, ctypes.c_wchar_p])(0x0002, False, OVERLAY_EVENT)
            if h:   # EVENT_MODIFY_STATE
                _pl_fn("kernel32", "SetEvent", W_BOOL, [W_HANDLE])(h)
                _pl_fn("kernel32", "CloseHandle", W_BOOL, [W_HANDLE])(h)
        except Exception:
            log_exc("overlay stop event")


def overlay_stop(disable=True):
    if disable:
        cfg = overlay_config_get()
        if cfg["enabled"]:
            cfg["enabled"] = False
            write_json(OVERLAY_FILE, cfg)
    if DEMO:
        with _OV_LOCK:
            _OV["demo_running"], _OV["demo_since"] = False, None
        emit("overlay", overlay_status())
        return overlay_status()
    st = _ov_status_file() or {}
    pid = st.get("pid")
    if overlay_runtime_alive(st):
        _ov_signal_stop()
        deadline = time.time() + 4.0
        while time.time() < deadline and _ov_pid_alive(pid):
            time.sleep(0.15)
        if _ov_pid_alive(pid) and IS_WIN:
            try:
                k = _pl_fn("kernel32", "OpenProcess", W_HANDLE, [W_DWORD, W_BOOL, W_DWORD])(0x0001, False, int(pid))
                if k:   # PROCESS_TERMINATE
                    _pl_fn("kernel32", "TerminateProcess", W_BOOL, [W_HANDLE, W_DWORD])(k, 1)
                    _pl_fn("kernel32", "CloseHandle", W_BOOL, [W_HANDLE])(k)
                log("overlay did not stop in 4 s; terminated", level="warn")
            except Exception:
                log_exc("overlay terminate")
    st = overlay_status()
    emit("overlay", st)
    return st


def overlay_send_cmd(cmd, **kw):
    """Command for the running runtime (session_start/session_stop/show/hide/quit). False when it is not running."""
    if DEMO or not overlay_runtime_alive():
        return False
    with _OV_LOCK:
        _OV["cmd_seq"] = max(_OV["cmd_seq"] + 1, int(time.time() * 1000))
        body = {"seq": _OV["cmd_seq"], "cmd": cmd, "t": time.time()}
        body.update(kw)
        _ov_write(OVERLAY_PATHS["cmd"], body)
    return True


def overlay_autostart():
    """Startup hook (lead: add to SRV_STARTUP_NAMES): bring the overlay back when it was left enabled."""
    try:
        if not DEMO and IS_WIN and overlay_config_get().get("enabled") and not overlay_runtime_alive():
            overlay_start()
    except Exception:
        log_exc("overlay autostart")


# ---------------------------------------------------------------------------
# Live sample (drives the preview). Demo: synthetic but realistic for his laptop in Deadlock.
# ---------------------------------------------------------------------------

_OV_T0 = time.time()


def _ov_demo_values(t):
    rnd = random.Random(int(t * 4))
    wave = math.sin(t / 7.0)
    fps = 281 + 24 * wave + rnd.gauss(0, 5)
    if rnd.random() < 0.06:
        fps -= rnd.uniform(25, 45)          # a fight, smoke, a big team fight
    fps = clamp(fps, 236, 318)
    low = clamp(fps * rnd.uniform(0.47, 0.58), 118, 172)
    ct = 86 + 4.5 * math.sin(t / 11.0) + rnd.gauss(0, 1.0)
    return {"fps": round(fps, 1), "fps_1low": round(low, 1), "frametime": round(1000.0 / fps, 2),
            "gpu_util": int(clamp(97 + rnd.gauss(0, 1.2), 90, 99)), "gpu_temp": int(round(74 + 3 * math.sin(t / 13.0) + rnd.gauss(0, .6))),
            "gpu_clock": int(round(2460 + 35 * math.sin(t / 5.0) + rnd.gauss(0, 10))), "gpu_mem_clock": 8001,
            "gpu_power": round(77.5 + 2.2 * math.sin(t / 4.0) + rnd.gauss(0, .6), 1),
            "vram": round(6.1 + 0.25 * abs(math.sin(t / 40.0)), 2),
            "cpu_util": round(clamp(44 + 9 * math.sin(t / 6.0) + rnd.gauss(0, 3), 25, 75), 1),
            "cpu_temp": round(clamp(ct, 80, 92), 1), "cpu_clock": int(round(4280 + 160 * math.sin(t / 3.0) + rnd.gauss(0, 40))),
            "cpu_power": round(48 + 6 * math.sin(t / 6.0), 1), "cpu_thr": 0, "gpu_reasons": 0x4,
            "ram": round(21.9 + 0.6 * abs(math.sin(t / 30.0)), 1), "latency": round(11.5 + 1.8 * math.sin(t / 4.0) + rnd.gauss(0, .5), 1),
            "battery": 100}


def _ov_demo_graph(t, n=60, seconds=10, metric="frametime"):
    out = []
    for i in range(n):
        tt = t - seconds + seconds * (i + 1) / float(n)
        v = _ov_demo_values(tt)
        ft = v["frametime"] * (2.6 if random.Random(int(tt * 37)).random() < 0.03 else 1.0)
        out.append(round(ft if metric == "frametime" else 1000.0 / ft, 2))
    return out


def _ov_decorate(s, cfg):
    rt = _ov_rt()
    items = OVERLAY_LAYOUT_SPEC["items"]
    s["text"] = {k: rt["fmt_value"](items[k], s.get(k)) for k in items}
    s["role"] = {k: rt["value_role"](items[k], s.get(k)) for k in items}
    return s


def overlay_sample():
    cfg = overlay_config_get()
    g = cfg["graph"]
    if DEMO:
        t = time.time()
        s = {"t": round(t, 3), "process": "deadlock.exe", "pid": 4242, "source": "demo"}
        s.update(_ov_demo_values(t))
        s["time"] = time.strftime("%H:%M")
        s["graph"] = _ov_demo_graph(t, 60, g["seconds"], g["metric"])
        s["graph_metric"] = g["metric"]
        return _ov_decorate(s, cfg)
    st = _ov_status_file()
    if overlay_runtime_alive(st) and isinstance(st.get("sample"), dict):
        s = dict(st["sample"])
        s["source"] = "runtime"
        s["graph_metric"] = g["metric"]
        return _ov_decorate(s, cfg)
    x = sensors_sample() or {}
    mem = x.get("gpu_mem_used_mb")
    s = {"t": round(time.time(), 3), "source": "volt", "process": None, "pid": None, "fps": None, "fps_1low": None,
         "frametime": None, "latency": None, "gpu_util": x.get("gpu_util"), "gpu_temp": x.get("gpu_temp"),
         "gpu_clock": x.get("gpu_clock"), "gpu_mem_clock": x.get("gpu_mem_clock"), "gpu_power": x.get("gpu_power_w"),
         "vram": round(mem / 1024.0, 2) if isinstance(mem, (int, float)) else None, "cpu_util": x.get("cpu_util"),
         "cpu_temp": x.get("cpu_temp"), "cpu_clock": x.get("cpu_eff_mhz"), "ram": x.get("ram_used_gb"),
         "time": time.strftime("%H:%M"), "battery": _ov_battery(), "graph": None, "graph_metric": g["metric"]}
    return _ov_decorate(s, cfg)


def _ov_battery():
    if not IS_WIN:
        return None
    try:
        class _SPS(ctypes.Structure):
            _fields_ = [("ac", W_BYTE), ("flag", W_BYTE), ("pct", W_BYTE), ("sys", W_BYTE), ("t", W_DWORD), ("f", W_DWORD)]
        s = _SPS()
        if _pl_fn("kernel32", "GetSystemPowerStatus", W_BOOL, [ctypes.c_void_p])(ctypes.byref(s)) and s.pct <= 100 \
                and not (s.flag & 128):
            return int(s.pct)
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@route("GET", "/api/overlay/config")
def api_overlay_config_get(req):
    return overlay_config_payload()


@route("POST", "/api/overlay/config")
def api_overlay_config_set(req):
    body = req.body if isinstance(req.body, dict) else {}
    cfg = overlay_config_set(body.get("config") if isinstance(body.get("config"), dict) else body)
    return overlay_config_payload(cfg)


@route("POST", "/api/overlay/preview_layout")
def api_overlay_preview_layout(req):
    """Boxes for an UNSAVED config (the page calls it while you drag a slider, nothing is written)."""
    body = req.body if isinstance(req.body, dict) else {}
    cfg = overlay_validate(body.get("config") if isinstance(body.get("config"), dict) else body, overlay_config_get())
    lay, col = overlay_layout(cfg)
    return {"config": cfg, "layout": lay, "colors": col}


@route("GET", "/api/overlay/status")
def api_overlay_status(req):
    return overlay_status()


@route("POST", "/api/overlay/start")
def api_overlay_start(req):
    return overlay_start()


@route("POST", "/api/overlay/stop")
def api_overlay_stop(req):
    return overlay_stop()


@route("GET", "/api/overlay/sample")
def api_overlay_sample(req):
    return overlay_sample()


# The runtime, kept as source (no triple double quotes inside). Written to volt_data/runtime/volt_overlay.py.
OVERLAY_RUNTIME_SRC = r'''# -*- coding: utf-8 -*-
# VOLT overlay runtime. volt.py writes this file at every start (local edits are overwritten).
# A tiny separate process: a click-through, topmost, layered window drawn with GDI. Nothing is injected into games.
# Data, all cheap: ONE PresentMon child streaming CSV (frames), NVML through ctypes (GPU), GetSystemTimes (CPU %),
# GlobalMemoryStatusEx (RAM), HWiNFO shared memory (CPU temperature and clock), GetSystemPowerStatus (battery).
# Usage: python -I volt_overlay.py <run.json>      (Linux/dev: python volt_overlay.py <run.json> --headless --fake)
import sys
import os
import json
import time
import math
import struct
import threading
import collections

RT_VERSION = 1
IS_WIN = sys.platform.startswith('win')
PTR64 = struct.calcsize('P') == 8

# Processes that present frames but are not games (never start an automatic session).
NOT_GAMES = frozenset((
    'explorer.exe', 'dwm.exe', 'msedge.exe', 'msedgewebview2.exe', 'chrome.exe', 'firefox.exe', 'opera.exe',
    'brave.exe', 'discord.exe', 'steam.exe', 'steamwebhelper.exe', 'python.exe', 'pythonw.exe', 'code.exe',
    'spotify.exe', 'obs64.exe', 'applicationframehost.exe', 'textinputhost.exe', 'searchhost.exe',
    'shellexperiencehost.exe', 'startmenuexperiencehost.exe', 'lockapp.exe', 'systemsettings.exe', 'taskmgr.exe',
    'hwinfo64.exe', 'whatsapp.exe', 'telegram.exe', 'slack.exe', 'teams.exe', 'ms-teams.exe', 'notepad.exe',
    'windowsterminal.exe', 'cmd.exe', 'powershell.exe', 'pwsh.exe', 'faceit.exe', 'epicgameslauncher.exe',
    'riotclientux.exe', 'riotclientservices.exe', 'battle.net.exe', 'eadesktop.exe', 'upc.exe', 'galaxyclient.exe',
    'overwolf.exe', 'nvidia app.exe', 'nvidia overlay.exe', 'omencommandcenterbackground.exe', 'hp.omen.omencommandcenter.exe',
    'presentmon.exe', 'vlc.exe', 'mpc-hc64.exe', 'photos.exe', 'winword.exe', 'excel.exe', 'powerpnt.exe',
    'acrobat.exe', 'devenv.exe', 'pycharm64.exe', 'idea64.exe', 'claude.exe', 'chatgpt.exe', 'cursor.exe'))


# ---------------------------------------------------------------------------------------------- pure helpers
# (volt.py executes this file as a module to reuse layout(), fmt_value(), colors() and parse_hotkey(), so the
# page preview and this renderer can never disagree)

def hex_rgb(s, default=(255, 255, 255)):
    try:
        s = str(s).strip().lstrip('#')
        if len(s) == 3:
            s = ''.join(c * 2 for c in s)
        if len(s) != 6:
            return default
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except (TypeError, ValueError):
        return default


def pctl(sorted_vals, p):
    'Linear-interpolated percentile of an already sorted list (p in 0..100).'
    n = len(sorted_vals)
    if not n:
        return None
    if n == 1:
        return float(sorted_vals[0])
    k = (n - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def fmt_value(item, v):
    if v is None:
        return '--'
    f = item.get('fmt', 'int')
    try:
        if f == 'text':
            return str(v)
        if f == '1f':
            return '%.1f' % float(v)
        return '%d' % int(round(float(v)))
    except (TypeError, ValueError):
        return '--'


def value_role(item, v):
    base = item.get('role', 'value')
    if v is None or isinstance(v, str):
        return base
    w, b = item.get('warn'), item.get('bad')
    if item.get('dir') == 'down':
        if b is not None and v <= b:
            return 'bad'
        if w is not None and v <= w:
            return 'warn'
    else:
        if b is not None and v >= b:
            return 'bad'
        if w is not None and v >= w:
            return 'warn'
    return base


def colors(cfg, spec):
    'Resolved colors for a config: {role: "#rrggbb"} plus panel/shadow flags and alphas.'
    th = spec['themes'].get(cfg.get('theme'), spec['themes']['volt'])
    out = dict((k, v) for k, v in th.items() if isinstance(v, str))
    acc = cfg.get('accent') or th.get('accent')
    out['accent'] = acc if th.get('accent_on', True) else th['value']
    out['graph'] = out['accent'] if th.get('accent_on', True) else th.get('graph', th['value'])
    out['panel'] = bool(th.get('panel', True))
    out['shadow_on'] = bool(th.get('shadow_on', False))
    out['bg_alpha'] = float(cfg.get('bg_opacity', 0.6)) if out['panel'] else 0.0
    out['border_alpha'] = float(th.get('border_alpha', 0.0)) if out['panel'] else 0.0
    out['opacity'] = float(cfg.get('opacity', 1.0))
    return out


def text_px(spec, style, scale):
    return max(6, int(round(spec['text'][style]['px'] * scale)))


def est_w(spec, cfg, style, nchars, scale):
    'Deterministic text width estimate (used only where a box must fit its text, the horizontal layout).'
    em = spec['char_em'].get(cfg.get('font', 'mono'), 0.6)
    tr = spec['text'][style].get('tracking', 0)
    return int(math.ceil(nchars * (text_px(spec, style, scale) * em + tr * scale)))


def layout(cfg, spec, lang='pt'):
    'Boxes in window pixels for a config. Value boxes carry no text (filled per sample); labels and units do.'
    sc = float(cfg.get('scale', 1.0) or 1.0)

    def S(v):
        return int(round(v * sc))
    items = spec['items']
    on = [it for it in (cfg.get('items') or []) if it.get('on') and it.get('id') in items]
    kind = cfg.get('layout') if cfg.get('layout') in spec['layouts'] else 'compact'
    L = spec['layouts'][kind]
    pad, row, gap = S(spec['pad']), S(spec['row_h']), S(spec['gap'])
    boxes = []

    def label_of(iid):
        t = items[iid]['label']
        return t.get(lang) or t.get('en')

    def add(iid, role, style, x, y, w, h, align, text=None):
        b = {'item': iid, 'role': role, 'style': style, 'x': x, 'y': y, 'w': w, 'h': h, 'align': align}
        if text is not None:
            b['text'] = text
        boxes.append(b)
    any_label = any(it.get('label') for it in on)
    g = cfg.get('graph') or {}
    gh = S(g.get('height', 36)) if g.get('on') else 0
    graph = None
    if kind == 'vertical':
        lw = S(L['label_w']) if any_label else 0
        vw, uw = S(L['value_w']), S(L['unit_w'])
        inner = lw + vw + gap + uw
        y = pad
        for it in on:
            iid = it['id']
            if it.get('label'):
                add(iid, 'label', 'label', pad, y, lw, row, 'left', label_of(iid))
            add(iid, 'value', 'value', pad + lw, y, vw, row, 'right')
            if items[iid].get('unit'):
                add(iid, 'unit', 'unit', pad + lw + vw + gap, y, uw, row, 'left', items[iid]['unit'])
            y += row
        w = pad * 2 + inner
    elif kind == 'horizontal':
        x = pad
        y = pad
        cg = S(L['cell_gap'])
        for it in on:
            iid = it['id']
            sp = items[iid]
            if it.get('label'):
                lt = label_of(iid)
                lw = est_w(spec, cfg, 'label', len(lt), sc)
                add(iid, 'label', 'label', x, y, lw, row, 'left', lt)
                x += lw + S(L['label_gap'])
            vw = est_w(spec, cfg, 'value', sp.get('chars', 3), sc)
            add(iid, 'value', 'value', x, y, vw, row, 'right')
            x += vw
            if sp.get('unit'):
                uw = est_w(spec, cfg, 'unit', len(sp['unit']), sc)
                add(iid, 'unit', 'unit', x + S(L['unit_gap']), y, uw, row, 'left', sp['unit'])
                x += S(L['unit_gap']) + uw
            x += cg
        if gh:
            gw = S(L['graph_w'])
            graph = {'x': x, 'y': y + S(2), 'w': gw, 'h': row - S(4)}
            x += gw + cg
        w = max(x - cg + pad, pad * 2 + S(20))
        h = pad * 2 + row
        return {'w': w, 'h': h, 'scale': sc, 'layout': kind, 'radius': S(spec['radius']), 'boxes': boxes, 'graph': graph}
    else:  # compact: hero FPS block, then a two-column grid
        lw = S(L['label_w']) if any_label else 0
        vw, uw = S(L['value_w']), S(L['unit_w'])
        cw = lw + vw + gap + uw
        cg = S(spec['col_gap'])
        inner = cw * 2 + cg
        y = pad
        ids = [it['id'] for it in on]
        rest = on
        if 'fps' in ids:
            hv_w, hv_h, hero_h = S(L['hero_value_w']), S(L['hero_value_h']), S(L['hero_h'])
            add('fps', 'value', 'hero', pad, y, hv_w, hv_h, 'left')
            add('fps', 'unit', 'hero_unit', pad, y + hv_h, hv_w, hero_h - hv_h, 'left', items['fps'].get('unit') or 'FPS')
            sx = pad + hv_w + gap
            sw = pad + inner - sx
            sy = y + S(L['side_top'])
            slw, suw, srh = S(L['side_label_w']), S(L['side_unit_w']), S(L['side_row_h'])
            for sid in ('fps_1low', 'frametime', 'latency'):
                if sid not in ids or sy + srh > y + hero_h + 1:
                    continue
                add(sid, 'label', 'mini_label', sx, sy, slw, srh, 'left', label_of(sid))
                add(sid, 'value', 'mini_value', sx + slw, sy, sw - slw - suw - gap, srh, 'right')
                if items[sid].get('unit'):
                    add(sid, 'unit', 'unit', sx + sw - suw, sy, suw, srh, 'left', items[sid]['unit'])
                sy += srh
            used = set(b['item'] for b in boxes)
            rest = [it for it in on if it['id'] not in used]
            y += hero_h + S(L['hero_gap'])
        for i, it in enumerate(rest):
            iid = it['id']
            cx = pad + (i % 2) * (cw + cg)
            cy = y + (i // 2) * row
            if it.get('label'):
                add(iid, 'label', 'label', cx, cy, lw, row, 'left', label_of(iid))
            add(iid, 'value', 'value', cx + lw, cy, vw, row, 'right')
            if items[iid].get('unit'):
                add(iid, 'unit', 'unit', cx + lw + vw + gap, cy, uw, row, 'left', items[iid]['unit'])
        y += ((len(rest) + 1) // 2) * row
        w = pad * 2 + inner
    if gh:
        gy = y + S(spec['graph']['gap_top'])
        graph = {'x': pad, 'y': gy, 'w': w - 2 * pad, 'h': gh}
        y = gy + gh
    h = max(y + pad, pad * 2 + S(10))
    return {'w': w, 'h': h, 'scale': sc, 'layout': kind, 'radius': S(spec['radius']), 'boxes': boxes, 'graph': graph}


VK_NAMES = {'INSERT': 0x2D, 'INS': 0x2D, 'DELETE': 0x2E, 'DEL': 0x2E, 'HOME': 0x24, 'END': 0x23, 'PAGEUP': 0x21,
            'PGUP': 0x21, 'PAGEDOWN': 0x22, 'PGDN': 0x22, 'PAUSE': 0x13, 'SCROLLLOCK': 0x91, 'SPACE': 0x20,
            'BACKQUOTE': 0xC0, 'TAB': 0x09}
MOD_BITS = {'CTRL': 2, 'CONTROL': 2, 'SHIFT': 4, 'ALT': 1, 'WIN': 8}


def parse_hotkey(s):
    'Ctrl+Shift+F10 -> (mods, vk, canonical) or None.'
    parts = [p.strip() for p in str(s or '').replace(' ', '').split('+') if p.strip()]
    if not parts or len(parts) > 4:
        return None
    mods = 0
    names = []
    for p in parts[:-1]:
        b = MOD_BITS.get(p.upper())
        if b is None or mods & b:
            return None
        mods |= b
        names.append({1: 'Alt', 2: 'Ctrl', 4: 'Shift', 8: 'Win'}[b])
    k = parts[-1].upper()
    vk = None
    if len(k) >= 2 and k[0] == 'F' and k[1:].isdigit() and 1 <= int(k[1:]) <= 24:
        vk = 0x70 + int(k[1:]) - 1
        kname = 'F%d' % int(k[1:])
    elif len(k) == 1 and (k.isalpha() or k.isdigit()) and k.isascii():
        vk = ord(k)
        kname = k
    elif k.startswith('NUM') and k[3:].isdigit() and len(k) == 4:
        vk = 0x60 + int(k[3:])
        kname = 'Num' + k[3:]
    elif k in VK_NAMES:
        vk = VK_NAMES[k]
        kname = parts[-1][:1].upper() + parts[-1][1:].lower()
    if vk is None:
        return None
    if not mods and not (0x70 <= vk <= 0x87 or vk in (0x13, 0x91)):
        return None  # a bare letter would swallow typing in every app
    order = ['Ctrl', 'Shift', 'Alt', 'Win']
    names.sort(key=order.index)
    return mods, vk, '+'.join(names + [kname])


class Frames(object):
    'Frames of one process: fixed-size ring of frame times (ms) + a pending list drained by the session recorder.'

    def __init__(self, cap=16384):
        self.ft = collections.deque(maxlen=cap)
        self.lat = collections.deque(maxlen=256)
        self.last_t = 0.0
        self.collect = False
        self.pending = []
        self.lock = threading.Lock()
        self.app = ''

    def add(self, ft, lat, now):
        self.ft.append(ft)
        if lat is not None:
            self.lat.append(lat)
        self.last_t = now
        if self.collect:
            with self.lock:
                if len(self.pending) < 50000:
                    self.pending.append(ft)

    def drain(self):
        with self.lock:
            p, self.pending = self.pending, []
        return p

    def window(self, ms):
        snap = list(self.ft)  # one C-level copy, safe against the reader thread
        acc = 0.0
        i = len(snap)
        while i > 0 and acc < ms:
            i -= 1
            acc += snap[i]
        return snap[i:]

    def live(self, now, stale_s=1.5):
        return bool(self.ft) and now - self.last_t <= stale_s

    def fps(self, now):
        if not self.live(now):
            return None
        w = self.window(1000.0)
        s = sum(w)
        return len(w) * 1000.0 / s if s > 0 else None

    def frametime(self, now, ms=500.0):
        if not self.live(now):
            return None
        w = self.window(ms)
        return sum(w) / len(w) if w else None

    def low1(self, now, window_s=10.0):
        if not self.live(now):
            return None
        w = sorted(self.window(window_s * 1000.0))
        p = pctl(w, 99.0)
        return 1000.0 / p if p else None

    def latency(self, now):
        if not self.live(now) or not self.lat:
            return None
        v = list(self.lat)[-30:]
        return sum(v) / len(v)

    def graph(self, now, seconds, npts, metric='frametime'):
        if not self.ft or now - self.last_t > seconds:
            return [None] * npts
        w = self.window(seconds * 1000.0)
        span = seconds * 1000.0
        out = [None] * npts
        sums = [0.0] * npts
        cnt = [0] * npts
        # newest frame at the right edge; walk back in time
        t = span
        for v in reversed(w):
            t -= v
            if t < 0:
                break
            k = int(t / span * npts)
            if k >= npts:
                k = npts - 1
            sums[k] += v
            cnt[k] += 1
            if metric == 'frametime' and (out[k] is None or v > out[k]):
                out[k] = v
        if metric == 'fps':
            out = [(c * 1000.0 / s) if s > 0 else None for s, c in zip(sums, cnt)]
        return out


class FtHist(object):
    'Session frame-time histogram, 0.1 ms bins up to 250 ms (fixed memory, exact enough for 1% / 0.1% lows).'
    BIN = 0.1
    N = 2501

    def __init__(self):
        self.c = [0] * self.N
        self.n = 0
        self.sum = 0.0
        self.max = 0.0

    def add_many(self, fts):
        c = self.c
        top = self.N - 1
        for v in fts:
            k = int(v * 10.0)
            c[k if k < top else top] += 1
            if v > self.max:
                self.max = v
        self.n += len(fts)
        self.sum += sum(fts)

    def sparse(self):
        return dict((str(i), v) for i, v in enumerate(self.c) if v)


def cstr(b):
    return b.split(b'\0', 1)[0].decode('latin-1', 'replace').strip()


HW_SIG = 0x53695748      # 'HWiS'
HW_DEAD = 0x44414544     # 'DEAD'


def hwinfo_index(read):
    'Find the readings we use in HWiNFO_SENSORS_SHARED_MEM2 (documented, packed). read(offset, size) -> bytes.'
    hdr = read(0, 44)
    if len(hdr) < 44:
        return None
    sig, _ver, _rev = struct.unpack_from('<III', hdr, 0)
    if sig != HW_SIG:
        return {'dead': sig == HW_DEAD}
    off_s, size_s, num_s, off_r, size_r, num_r = struct.unpack_from('<6I', hdr, 20)
    if not (264 <= size_s <= 4096 and 316 <= size_r <= 4096 and num_s <= 1024 and num_r <= 16384):
        return None
    sensors = []
    for i in range(num_s):
        sensors.append(cstr(read(off_s + i * size_s + 8, 128)))
    temps, clocks_p, clocks, eff, thr, power, hot = {}, [], [], None, [], None, None
    for j in range(num_r):
        b = read(off_r + j * size_r, 284)
        if len(b) < 284:
            break
        typ, sidx = struct.unpack_from('<II', b, 0)
        label = cstr(b[12:140])
        sname = sensors[sidx] if sidx < len(sensors) else ''
        is_cpu = sname.startswith('CPU [')
        if is_cpu and typ == 1 and label in ('CPU Package', 'Core Max', 'CPU (Tctl/Tdie)', 'CPU (Tdie)', 'CPU Die (average)'):
            temps.setdefault(label, j)
        elif is_cpu and typ == 6:
            low = label.lower()
            if low == 'average effective clock':
                eff = j
            elif low.startswith('p-core ') and low.endswith(' clock') and 'effective' not in low:
                clocks_p.append(j)
            elif low.startswith('core ') and low.endswith(' clock') and 'effective' not in low:
                clocks.append(j)
        elif is_cpu and typ == 8 and 'thermal throttling' in label.lower():
            thr.append(j)
        elif is_cpu and typ == 5 and label == 'CPU Package Power':
            power = j
        elif sname.startswith('GPU [') and typ == 1 and label == 'GPU Hot Spot Temperature' and hot is None:
            hot = j
    temp = None
    for k in ('CPU Package', 'CPU (Tctl/Tdie)', 'CPU (Tdie)', 'Core Max', 'CPU Die (average)'):
        if k in temps:
            temp = temps[k]
            break
    return {'off_r': off_r, 'size_r': size_r, 'num_r': num_r, 'cpu_temp': temp,
            'cpu_clock': clocks_p or clocks or ([eff] if eff is not None else []), 'cpu_thr': thr,
            'cpu_power': power, 'gpu_hotspot': hot}


def hwinfo_values(read, idx):
    def val(j):
        b = read(idx['off_r'] + j * idx['size_r'] + 284, 8)
        return struct.unpack('<d', b)[0] if len(b) == 8 else None
    out = {}
    if idx.get('cpu_temp') is not None:
        out['cpu_temp'] = val(idx['cpu_temp'])
    if idx.get('cpu_clock'):
        v = [x for x in (val(j) for j in idx['cpu_clock']) if x]
        out['cpu_clock'] = sum(v) / len(v) if v else None
    if idx.get('cpu_thr'):
        v = [x for x in (val(j) for j in idx['cpu_thr']) if x is not None]
        out['cpu_thr'] = 1 if v and max(v) >= 0.5 else 0
    if idx.get('cpu_power') is not None:
        out['cpu_power'] = val(idx['cpu_power'])
    if idx.get('gpu_hotspot') is not None:
        out['gpu_hotspot'] = val(idx['gpu_hotspot'])
    return out


def pm_columns(cols):
    'PresentMon header -> indices. 1.x/2.4+: MsBetweenPresents, 2.1-2.3: FrameTime, 2.0: CPUBusy+CPUWait.'
    c = [x.strip().strip('"').lower() for x in cols]

    def ix(*names):
        for n in names:
            if n in c:
                return c.index(n)
        return None
    out = {'app': ix('application'), 'pid': ix('processid'), 'ft': ix('msbetweenpresents', 'frametime'),
           'busy': ix('cpubusy'), 'wait': ix('cpuwait'),
           'lat': ix('mspclatency', 'pclatency', 'msallinputtophotonlatency', 'allinputtophotonlatency')}
    if out['app'] is None or out['pid'] is None or (out['ft'] is None and (out['busy'] is None or out['wait'] is None)):
        return None
    out['max'] = max(v for v in out.values() if v is not None)
    return out


def safe_name(s):
    s = ''.join(ch if (ch.isalnum() and ord(ch) < 128) or ch in '-_' else '_' for ch in str(s or 'game'))
    return s.strip('_')[:32] or 'game'


def write_atomic(path, obj):
    tmp = '%s.%d.tmp' % (path, os.getpid())
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    for i in range(5):   # Windows refuses to replace a file another process is reading at this instant
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 4:
                raise
            time.sleep(0.05)


def boot_epoch():
    'Wall-clock time of the last boot, or None.'
    try:
        if IS_WIN:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.GetTickCount64.restype = ctypes.c_ulonglong
            return time.time() - k32.GetTickCount64() / 1000.0
        with open('/proc/uptime', 'r') as f:
            return time.time() - float(f.read().split()[0])
    except Exception:
        return None


def read_oc_state(path, boot=None):
    # GPU offsets for the session meta, from the small state file volt.py writes at every offset change (83_oc).
    # A file from an earlier boot means stock (a reboot clears the driver offsets). No file: unknown (None).
    if not path:
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            d = json.load(f)
        c, m = int(d.get('core_mhz') or 0), int(d.get('mem_mhz') or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    b = d.get('boot')
    if boot and isinstance(b, (int, float)) and abs(b - boot) > 180:
        return {'core_mhz': 0, 'mem_mhz': 0}
    return {'core_mhz': c, 'mem_mhz': m}


class Recorder(object):
    'One session at a time: 1 sample/s to <id>.jsonl, meta (with the frame-time histogram) to <id>.meta.json.'

    MIN_AUTO_S = 60.0

    def __init__(self, folder, oc_path=None):
        self.folder = folder
        self.active = None
        self.oc_path = oc_path
        self.boot = boot_epoch()

    def start(self, game, pid, label=None, source='overlay', auto=True, now=None):
        now = now or time.time()
        sid = 's%s_%s' % (time.strftime('%Y%m%d_%H%M%S', time.localtime(now)), safe_name(os.path.splitext(game or 'game')[0]))
        os.makedirs(self.folder, exist_ok=True)
        self.active = {'id': sid, 'game': game, 'pid': pid, 'label': label, 'source': source, 'auto': auto,
                       'start': now, 'last_frame': now if pid else 0.0, 'samples': 0, 'hist': FtHist(),
                       'f': open(os.path.join(self.folder, sid + '.jsonl'), 'a', encoding='utf-8'), 'meta_t': 0.0,
                       'oc_start': read_oc_state(self.oc_path, self.boot), 'oc_changed': False}
        self.flush_meta(now)
        return sid

    def add(self, sample, fts, now):
        a = self.active
        if a is None:
            return
        if fts:
            a['hist'].add_many(fts)
            a['last_frame'] = now
        a['f'].write(json.dumps(sample, separators=(',', ':')) + '\n')
        a['f'].flush()
        a['samples'] += 1
        if now - a['meta_t'] >= 30:
            self.flush_meta(now)

    def meta(self, now, active=True):
        a = self.active
        h = a['hist']
        end = now
        if not active and a['auto'] and a['last_frame']:
            end = min(now, a['last_frame'])
        out = {'id': a['id'], 'version': RT_VERSION, 'game': a['game'], 'label': a['label'], 'process': a['game'],
               'source': a['source'], 'start': round(a['start'], 3), 'end': round(end, 3),
               'seconds': int(round(end - a['start'])), 'samples': a['samples'], 'active': active,
               'last_frame_ts': round(a['last_frame'], 3) if a['last_frame'] else None,
               'frames': h.n, 'ft_sum_ms': round(h.sum, 3), 'ft_max': round(h.max, 3), 'ft_bin_ms': FtHist.BIN,
               'ft_hist': h.sparse()}
        if a.get('oc_start') is not None:      # read at start and at every meta flush (30 s) and at the end
            cur = read_oc_state(self.oc_path, self.boot) or a['oc_start']
            if cur != a['oc_start']:
                a['oc_changed'] = True
            out['oc'] = {'start': a['oc_start'], 'end': cur, 'changed': a['oc_changed'], 'src': 'state_file'}
        return out

    def flush_meta(self, now, active=True):
        a = self.active
        if a is None:
            return
        a['meta_t'] = now
        try:
            write_atomic(os.path.join(self.folder, a['id'] + '.meta.json'), self.meta(now, active))
        except OSError:
            pass

    def stop(self, now=None, reason='stop'):
        a = self.active
        if a is None:
            return None
        now = now or time.time()
        self.flush_meta(now, active=False)
        try:
            a['f'].close()
        except OSError:
            pass
        self.active = None
        played = (a['last_frame'] or now) - a['start']
        if a['auto'] and played < self.MIN_AUTO_S:      # a launcher or a video for a few seconds: not a session
            for ext in ('.jsonl', '.meta.json'):
                try:
                    os.remove(os.path.join(self.folder, a['id'] + ext))
                except OSError:
                    pass
            return None
        return a['id']


def note(en, pt):
    return {'en': en, 'pt': pt}


# ---------------------------------------------------------------------------------------------- Win32 (ctypes)

if IS_WIN:
    import ctypes
    import subprocess
    from ctypes import byref, sizeof, POINTER, Structure

    c_ = ctypes
    HANDLE = HWND = HDC = HGDI = HINST = c_.c_void_p
    UINT = DWORD = c_.c_uint32
    INT = LONG = BOOL = c_.c_int32
    WORD = c_.c_uint16
    BYTE = c_.c_ubyte
    WPARAM = c_.c_size_t      # UINT_PTR
    LPARAM = c_.c_ssize_t     # LONG_PTR
    LRESULT = c_.c_ssize_t    # LONG_PTR
    SIZE_T = c_.c_size_t
    ULL = c_.c_uint64
    WNDPROC = c_.WINFUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)
    MAXPTR = (1 << (8 * sizeof(c_.c_void_p))) - 1

    class POINT(Structure):
        _fields_ = [('x', LONG), ('y', LONG)]

    class SIZE(Structure):
        _fields_ = [('cx', LONG), ('cy', LONG)]

    class RECT(Structure):
        _fields_ = [('left', LONG), ('top', LONG), ('right', LONG), ('bottom', LONG)]

    class MSG(Structure):
        _fields_ = [('hwnd', HWND), ('message', UINT), ('wParam', WPARAM), ('lParam', LPARAM), ('time', DWORD),
                    ('pt', POINT), ('lPrivate', DWORD)]

    class WNDCLASSEXW(Structure):
        _fields_ = [('cbSize', UINT), ('style', UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', INT),
                    ('cbWndExtra', INT), ('hInstance', HINST), ('hIcon', HANDLE), ('hCursor', HANDLE),
                    ('hbrBackground', HANDLE), ('lpszMenuName', c_.c_wchar_p), ('lpszClassName', c_.c_wchar_p),
                    ('hIconSm', HANDLE)]

    class BLENDFUNCTION(Structure):
        _fields_ = [('BlendOp', BYTE), ('BlendFlags', BYTE), ('SourceConstantAlpha', BYTE), ('AlphaFormat', BYTE)]

    class BITMAPINFOHEADER(Structure):
        _fields_ = [('biSize', DWORD), ('biWidth', LONG), ('biHeight', LONG), ('biPlanes', WORD), ('biBitCount', WORD),
                    ('biCompression', DWORD), ('biSizeImage', DWORD), ('biXPelsPerMeter', LONG),
                    ('biYPelsPerMeter', LONG), ('biClrUsed', DWORD), ('biClrImportant', DWORD)]

    class BITMAPINFO(Structure):
        _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', DWORD * 1)]

    class MONITORINFO(Structure):
        _fields_ = [('cbSize', DWORD), ('rcMonitor', RECT), ('rcWork', RECT), ('dwFlags', DWORD)]

    class MEMORYSTATUSEX(Structure):
        _fields_ = [('dwLength', DWORD), ('dwMemoryLoad', DWORD), ('ullTotalPhys', ULL), ('ullAvailPhys', ULL),
                    ('ullTotalPageFile', ULL), ('ullAvailPageFile', ULL), ('ullTotalVirtual', ULL),
                    ('ullAvailVirtual', ULL), ('ullAvailExtendedVirtual', ULL)]

    class SYSTEM_POWER_STATUS(Structure):
        _fields_ = [('ACLineStatus', BYTE), ('BatteryFlag', BYTE), ('BatteryLifePercent', BYTE),
                    ('SystemStatusFlag', BYTE), ('BatteryLifeTime', DWORD), ('BatteryFullLifeTime', DWORD)]

    class PROCESS_MEMORY_COUNTERS(Structure):
        _fields_ = [('cb', DWORD), ('PageFaultCount', DWORD), ('PeakWorkingSetSize', SIZE_T),
                    ('WorkingSetSize', SIZE_T), ('QuotaPeakPagedPoolUsage', SIZE_T), ('QuotaPagedPoolUsage', SIZE_T),
                    ('QuotaPeakNonPagedPoolUsage', SIZE_T), ('QuotaNonPagedPoolUsage', SIZE_T),
                    ('PagefileUsage', SIZE_T), ('PeakPagefileUsage', SIZE_T)]

    class MEMORY_BASIC_INFORMATION(Structure):
        _fields_ = ([('BaseAddress', c_.c_void_p), ('AllocationBase', c_.c_void_p), ('AllocationProtect', DWORD)]
                    + ([('PartitionId', WORD)] if PTR64 else [])
                    + [('RegionSize', SIZE_T), ('State', DWORD), ('Protect', DWORD), ('Type', DWORD)])

    class IO_COUNTERS(Structure):
        _fields_ = [(n, ULL) for n in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                                       'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(Structure):
        _fields_ = [('PerProcessUserTimeLimit', c_.c_int64), ('PerJobUserTimeLimit', c_.c_int64),
                    ('LimitFlags', DWORD), ('MinimumWorkingSetSize', SIZE_T), ('MaximumWorkingSetSize', SIZE_T),
                    ('ActiveProcessLimit', DWORD), ('Affinity', SIZE_T), ('PriorityClass', DWORD),
                    ('SchedulingClass', DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(Structure):
        _fields_ = [('BasicLimitInformation', JOBOBJECT_BASIC_LIMIT_INFORMATION), ('IoInfo', IO_COUNTERS),
                    ('ProcessMemoryLimit', SIZE_T), ('JobMemoryLimit', SIZE_T), ('PeakProcessMemoryUsed', SIZE_T),
                    ('PeakJobMemoryUsed', SIZE_T)]

    class PROCESS_POWER_THROTTLING_STATE(Structure):
        _fields_ = [('Version', c_.c_uint32), ('ControlMask', c_.c_uint32), ('StateMask', c_.c_uint32)]

    class NVML_UTIL(Structure):
        _fields_ = [('gpu', c_.c_uint), ('memory', c_.c_uint)]

    class NVML_MEM(Structure):
        _fields_ = [('total', c_.c_ulonglong), ('free', c_.c_ulonglong), ('used', c_.c_ulonglong)]

    _DLLS = {}

    def fn(dll, name, restype, argtypes):
        d = _DLLS.get(dll)
        if d is None:
            d = _DLLS[dll] = c_.WinDLL(dll, use_last_error=True)
        f = getattr(d, name)
        f.restype = restype
        f.argtypes = argtypes
        return f

    class W(object):
        'Every Win32 call this runtime makes, with explicit 64-bit-safe signatures.'
        pass

    def win32():
        w = W()
        u, g, k = 'user32', 'gdi32', 'kernel32'
        w.RegisterClassExW = fn(u, 'RegisterClassExW', WORD, [POINTER(WNDCLASSEXW)])
        w.CreateWindowExW = fn(u, 'CreateWindowExW', HWND, [DWORD, c_.c_wchar_p, c_.c_wchar_p, DWORD, INT, INT, INT, INT,
                                                            HWND, HANDLE, HINST, c_.c_void_p])
        w.DefWindowProcW = fn(u, 'DefWindowProcW', LRESULT, [HWND, UINT, WPARAM, LPARAM])
        w.DestroyWindow = fn(u, 'DestroyWindow', BOOL, [HWND])
        w.ShowWindow = fn(u, 'ShowWindow', BOOL, [HWND, INT])
        w.PeekMessageW = fn(u, 'PeekMessageW', BOOL, [POINTER(MSG), HWND, UINT, UINT, UINT])
        w.TranslateMessage = fn(u, 'TranslateMessage', BOOL, [POINTER(MSG)])
        w.DispatchMessageW = fn(u, 'DispatchMessageW', LRESULT, [POINTER(MSG)])
        w.MsgWaitForMultipleObjects = fn(u, 'MsgWaitForMultipleObjects', DWORD, [DWORD, POINTER(HANDLE), BOOL, DWORD, DWORD])
        w.UpdateLayeredWindow = fn(u, 'UpdateLayeredWindow', BOOL, [HWND, HDC, POINTER(POINT), POINTER(SIZE), HDC,
                                                                    POINTER(POINT), DWORD, POINTER(BLENDFUNCTION), DWORD])
        w.GetDC = fn(u, 'GetDC', HDC, [HWND])
        w.ReleaseDC = fn(u, 'ReleaseDC', INT, [HWND, HDC])
        w.RegisterHotKey = fn(u, 'RegisterHotKey', BOOL, [HWND, INT, UINT, UINT])
        w.UnregisterHotKey = fn(u, 'UnregisterHotKey', BOOL, [HWND, INT])
        w.GetForegroundWindow = fn(u, 'GetForegroundWindow', HWND, [])
        w.GetWindowThreadProcessId = fn(u, 'GetWindowThreadProcessId', DWORD, [HWND, POINTER(DWORD)])
        w.GetWindowRect = fn(u, 'GetWindowRect', BOOL, [HWND, POINTER(RECT)])
        w.MonitorFromWindow = fn(u, 'MonitorFromWindow', HANDLE, [HWND, DWORD])
        w.GetMonitorInfoW = fn(u, 'GetMonitorInfoW', BOOL, [HANDLE, POINTER(MONITORINFO)])
        w.SetWindowPos = fn(u, 'SetWindowPos', BOOL, [HWND, HWND, INT, INT, INT, INT, UINT])
        w.DrawTextW = fn(u, 'DrawTextW', INT, [HDC, c_.c_wchar_p, INT, POINTER(RECT), UINT])
        w.CreateCompatibleDC = fn(g, 'CreateCompatibleDC', HDC, [HDC])
        w.DeleteDC = fn(g, 'DeleteDC', BOOL, [HDC])
        w.CreateDIBSection = fn(g, 'CreateDIBSection', HGDI, [HDC, POINTER(BITMAPINFO), UINT, POINTER(c_.c_void_p),
                                                              HANDLE, DWORD])
        w.SelectObject = fn(g, 'SelectObject', HGDI, [HDC, HGDI])
        w.DeleteObject = fn(g, 'DeleteObject', BOOL, [HGDI])
        w.GetStockObject = fn(g, 'GetStockObject', HGDI, [INT])
        w.CreateFontW = fn(g, 'CreateFontW', HGDI, [INT, INT, INT, INT, INT, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD,
                                                    DWORD, DWORD, c_.c_wchar_p])
        w.SetTextColor = fn(g, 'SetTextColor', DWORD, [HDC, DWORD])
        w.SetBkMode = fn(g, 'SetBkMode', INT, [HDC, INT])
        w.SetTextCharacterExtra = fn(g, 'SetTextCharacterExtra', INT, [HDC, INT])
        w.CreateSolidBrush = fn(g, 'CreateSolidBrush', HGDI, [DWORD])
        w.CreatePen = fn(g, 'CreatePen', HGDI, [INT, INT, DWORD])
        w.RoundRect = fn(g, 'RoundRect', BOOL, [HDC, INT, INT, INT, INT, INT, INT])
        w.Rectangle = fn(g, 'Rectangle', BOOL, [HDC, INT, INT, INT, INT])
        w.Polygon = fn(g, 'Polygon', BOOL, [HDC, POINTER(POINT), INT])
        w.Polyline = fn(g, 'Polyline', BOOL, [HDC, POINTER(POINT), INT])
        w.GdiFlush = fn(g, 'GdiFlush', BOOL, [])
        w.GetModuleHandleW = fn(k, 'GetModuleHandleW', HINST, [c_.c_wchar_p])
        w.CreateEventW = fn(k, 'CreateEventW', HANDLE, [c_.c_void_p, BOOL, BOOL, c_.c_wchar_p])
        w.CreateMutexW = fn(k, 'CreateMutexW', HANDLE, [c_.c_void_p, BOOL, c_.c_wchar_p])
        w.CloseHandle = fn(k, 'CloseHandle', BOOL, [HANDLE])
        w.GetSystemTimes = fn(k, 'GetSystemTimes', BOOL, [POINTER(ULL), POINTER(ULL), POINTER(ULL)])
        w.GlobalMemoryStatusEx = fn(k, 'GlobalMemoryStatusEx', BOOL, [POINTER(MEMORYSTATUSEX)])
        w.GetSystemPowerStatus = fn(k, 'GetSystemPowerStatus', BOOL, [POINTER(SYSTEM_POWER_STATUS)])
        w.OpenFileMappingW = fn(k, 'OpenFileMappingW', HANDLE, [DWORD, BOOL, c_.c_wchar_p])
        w.MapViewOfFile = fn(k, 'MapViewOfFile', c_.c_void_p, [HANDLE, DWORD, DWORD, DWORD, SIZE_T])
        w.UnmapViewOfFile = fn(k, 'UnmapViewOfFile', BOOL, [c_.c_void_p])
        w.VirtualQuery = fn(k, 'VirtualQuery', SIZE_T, [c_.c_void_p, POINTER(MEMORY_BASIC_INFORMATION), SIZE_T])
        w.GetCurrentProcess = fn(k, 'GetCurrentProcess', HANDLE, [])
        w.GetProcessTimes = fn(k, 'GetProcessTimes', BOOL, [HANDLE, POINTER(ULL), POINTER(ULL), POINTER(ULL), POINTER(ULL)])
        w.K32GetProcessMemoryInfo = fn(k, 'K32GetProcessMemoryInfo', BOOL, [HANDLE, POINTER(PROCESS_MEMORY_COUNTERS), DWORD])
        w.OpenProcess = fn(k, 'OpenProcess', HANDLE, [DWORD, BOOL, DWORD])
        w.QueryFullProcessImageNameW = fn(k, 'QueryFullProcessImageNameW', BOOL, [HANDLE, DWORD, c_.c_wchar_p, POINTER(DWORD)])
        w.CreateJobObjectW = fn(k, 'CreateJobObjectW', HANDLE, [c_.c_void_p, c_.c_wchar_p])
        w.SetInformationJobObject = fn(k, 'SetInformationJobObject', BOOL, [HANDLE, INT, c_.c_void_p, DWORD])
        w.AssignProcessToJobObject = fn(k, 'AssignProcessToJobObject', BOOL, [HANDLE, HANDLE])
        w.SetPriorityClass = fn(k, 'SetPriorityClass', BOOL, [HANDLE, DWORD])
        try:
            w.SetProcessInformation = fn(k, 'SetProcessInformation', BOOL, [HANDLE, INT, c_.c_void_p, DWORD])
        except AttributeError:
            w.SetProcessInformation = None
        try:
            w.SetProcessDpiAwarenessContext = fn(u, 'SetProcessDpiAwarenessContext', BOOL, [HANDLE])
        except AttributeError:
            w.SetProcessDpiAwarenessContext = None
        w.SetProcessDPIAware = fn(u, 'SetProcessDPIAware', BOOL, [])
        w.IsUserAnAdmin = fn('shell32', 'IsUserAnAdmin', BOOL, [])
        return w

    class Nvml(object):
        'NVIDIA Management Library from the driver (System32\\nvml.dll). Never spawns nvidia-smi.'

        def __init__(self):
            self.ok = False
            self.h = c_.c_void_p()
            self.dll = None
            self.reasons = None
            root = os.environ.get('SystemRoot', 'C:\\Windows')
            pf = os.environ.get('ProgramW6432') or os.environ.get('ProgramFiles') or 'C:\\Program Files'
            for p in (os.path.join(root, 'System32', 'nvml.dll'), os.path.join(pf, 'NVIDIA Corporation', 'NVSMI', 'nvml.dll')):
                if not os.path.isfile(p):
                    continue
                try:
                    d = c_.CDLL(p)
                    init = d.nvmlInit_v2
                    init.restype, init.argtypes = c_.c_int, []
                    if init() != 0:
                        continue
                    gh = d.nvmlDeviceGetHandleByIndex_v2
                    gh.restype, gh.argtypes = c_.c_int, [c_.c_uint, POINTER(c_.c_void_p)]
                    if gh(0, byref(self.h)) != 0:
                        continue
                    sig = [
                        ('nvmlDeviceGetTemperature', [c_.c_void_p, c_.c_int, POINTER(c_.c_uint)]),
                        ('nvmlDeviceGetUtilizationRates', [c_.c_void_p, POINTER(NVML_UTIL)]),
                        ('nvmlDeviceGetClockInfo', [c_.c_void_p, c_.c_int, POINTER(c_.c_uint)]),
                        ('nvmlDeviceGetPowerUsage', [c_.c_void_p, POINTER(c_.c_uint)]),
                        ('nvmlDeviceGetMemoryInfo', [c_.c_void_p, POINTER(NVML_MEM)]),
                    ]
                    for name, at in sig:
                        f = getattr(d, name)
                        f.restype, f.argtypes = c_.c_int, at
                    for name in ('nvmlDeviceGetCurrentClocksEventReasons', 'nvmlDeviceGetCurrentClocksThrottleReasons'):
                        try:
                            f = getattr(d, name)
                            f.restype, f.argtypes = c_.c_int, [c_.c_void_p, POINTER(c_.c_ulonglong)]
                            self.reasons = f
                            break
                        except AttributeError:
                            pass
                    self.dll = d
                    self.ok = True
                    break
                except (OSError, AttributeError):
                    continue
            self.u = c_.c_uint()
            self.util = NVML_UTIL()
            self.mem = NVML_MEM()
            self.r = c_.c_ulonglong()

        def read(self):
            if not self.ok:
                return {}
            d, h, u = self.dll, self.h, self.u
            out = {}
            if d.nvmlDeviceGetTemperature(h, 0, byref(u)) == 0:
                out['gpu_temp'] = u.value
            if d.nvmlDeviceGetUtilizationRates(h, byref(self.util)) == 0:
                out['gpu_util'] = self.util.gpu
            if d.nvmlDeviceGetClockInfo(h, 0, byref(u)) == 0:      # NVML_CLOCK_GRAPHICS
                out['gpu_clock'] = u.value
            if d.nvmlDeviceGetClockInfo(h, 2, byref(u)) == 0:      # NVML_CLOCK_MEM
                out['gpu_mem_clock'] = u.value
            if d.nvmlDeviceGetPowerUsage(h, byref(u)) == 0:
                out['gpu_power'] = u.value / 1000.0
            if d.nvmlDeviceGetMemoryInfo(h, byref(self.mem)) == 0:
                out['vram'] = self.mem.used / 1073741824.0
                out['vram_total'] = self.mem.total / 1073741824.0
            if self.reasons is not None and self.reasons(h, byref(self.r)) == 0:
                out['gpu_reasons'] = int(self.r.value)
            return out

    class HwInfo(object):
        'Global\\HWiNFO_SENS_SM2 (HWiNFO > Settings > Shared Memory Support).'

        def __init__(self, w):
            self.w = w
            self.h = None
            self.base = None
            self.size = 0
            self.idx = None
            self.next_try = 0.0
            self.idx_t = 0.0

        def _read(self, off, n):
            if off < 0 or off + n > self.size:
                return b''
            return c_.string_at(self.base + off, n)

        def close(self):
            if self.base:
                self.w.UnmapViewOfFile(self.base)
            if self.h:
                self.w.CloseHandle(self.h)
            self.h = self.base = None
            self.idx = None

        def read(self, now):
            if self.base is None:
                if now < self.next_try:
                    return {}
                self.next_try = now + 30.0
                h = self.w.OpenFileMappingW(4, False, 'Global\\HWiNFO_SENS_SM2')   # FILE_MAP_READ
                if not h:
                    return {}
                base = self.w.MapViewOfFile(h, 4, 0, 0, 0)
                if not base:
                    self.w.CloseHandle(h)
                    return {}
                mbi = MEMORY_BASIC_INFORMATION()
                if not self.w.VirtualQuery(base, byref(mbi), sizeof(mbi)):
                    self.w.UnmapViewOfFile(base)
                    self.w.CloseHandle(h)
                    return {}
                self.h, self.base, self.size = h, base, int(mbi.RegionSize)
                self.idx = None
            try:
                if self._read(0, 4) != b'HWiS':          # HWiNFO closed (DEAD) or the block was reset
                    self.close()
                    return {}
                if self.idx is None or now - self.idx_t > 60.0:
                    self.idx = hwinfo_index(self._read)
                    self.idx_t = now
                if not self.idx or self.idx.get('dead') is not None:
                    self.close()
                    return {}
                return hwinfo_values(self._read, self.idx)
            except (struct.error, OSError, ValueError):
                self.close()
                return {}

    class PresentMonFeed(object):
        'ONE PresentMon child for every process, CSV on stdout; only the foreground and the session pid are kept.'

        def __init__(self, exe, v1, w):
            self.exe, self.v1, self.w = exe, v1, w
            self.proc = None
            self.job = None
            self.state = 'missing' if not exe else 'off'
            self.fg_pid = 0
            self.sess_pid = 0
            self.stats = {}
            self.apps = {}
            self.lines = 0
            self.started = 0.0

        def start(self):
            if not self.exe or not os.path.isfile(self.exe):
                self.state = 'missing'
                return
            d = '-' if self.v1 else '--'
            args = [self.exe, d + 'output_stdout', d + 'session_name', 'VOLT_Overlay', d + 'stop_existing_session',
                    d + 'exclude', 'dwm.exe']
            args += [d + 'no_top'] if self.v1 else ['--no_console_stats']
            try:
                self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, creationflags=0x08000000,
                                             cwd=os.path.dirname(self.exe), bufsize=65536, close_fds=True)
            except OSError:
                self.state = 'failed'
                return
            self.started = time.time()
            self.state = 'starting'
            try:  # the child dies with us even if we are killed (job closes with our last handle)
                job = self.w.CreateJobObjectW(None, None)
                if job:
                    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
                    info.BasicLimitInformation.LimitFlags = 0x2000      # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    self.w.SetInformationJobObject(job, 9, byref(info), sizeof(info))
                    self.w.AssignProcessToJobObject(job, int(self.proc._handle))
                    self.job = job
            except Exception:
                pass
            t = threading.Thread(target=self._reader, name='pm-read', daemon=True)
            t.start()

        def _reader(self):
            cols = None
            f = self.proc.stdout
            try:
                for raw in f:
                    if cols is None:
                        cols = pm_columns(raw.decode('utf-8', 'replace').lstrip('\ufeff').strip().split(','))
                        continue
                    parts = raw.split(b',', cols['max'] + 1)
                    if len(parts) <= cols['max']:
                        continue
                    try:
                        pid = int(parts[cols['pid']])
                    except ValueError:
                        continue
                    self.lines += 1
                    now = time.time()
                    a = self.apps.get(pid)
                    if a is None or now - a[1] > 2.0:
                        if len(self.apps) > 256:
                            self.apps.clear()
                        self.apps[pid] = (parts[cols['app']].decode('utf-8', 'replace').strip(), now)
                    if pid != self.fg_pid and pid != self.sess_pid:
                        continue
                    try:
                        if cols['ft'] is not None:
                            ft = float(parts[cols['ft']])
                        else:
                            ft = float(parts[cols['busy']]) + float(parts[cols['wait']])
                    except ValueError:
                        continue
                    if not 0.05 < ft < 5000.0:
                        continue
                    lat = None
                    if cols['lat'] is not None:
                        try:
                            lat = float(parts[cols['lat']])
                        except ValueError:
                            pass
                    st = self.stats.get(pid)
                    if st is None:
                        st = self.stats[pid] = Frames()
                    st.add(ft, lat, now)
            except (OSError, ValueError):
                pass

        def poll_state(self, now):
            if self.proc is None:
                return self.state
            if self.proc.poll() is not None:
                self.state = 'failed'
            elif self.lines:
                self.state = 'running'
            elif now - self.started > 8:
                self.state = 'silent'
            return self.state

        def prune(self):
            for pid in list(self.stats):
                if pid not in (self.fg_pid, self.sess_pid):
                    self.stats.pop(pid, None)

        def stop(self):
            p, self.proc = self.proc, None
            if p is not None:
                try:
                    p.terminate()
                    p.wait(3)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
            if self.job:
                self.w.CloseHandle(self.job)
                self.job = None

    class Renderer(object):
        'GDI into a 32-bit DIB, drawn twice (over black and over white): the difference gives exact per-pixel alpha.'

        def __init__(self, w):
            self.w = w
            self.dc = w.CreateCompatibleDC(None)
            self.bmp = None
            self.old = None
            self.bits = c_.c_void_p()
            self.size = (0, 0)
            self.fonts = {}

        def ensure(self, wpx, hpx):
            if self.size == (wpx, hpx) and self.bmp:
                return
            if self.bmp:
                self.w.SelectObject(self.dc, self.old)
                self.w.DeleteObject(self.bmp)
            bi = BITMAPINFO()
            bh = bi.bmiHeader
            bh.biSize = sizeof(BITMAPINFOHEADER)
            bh.biWidth, bh.biHeight = wpx, -hpx      # top-down
            bh.biPlanes, bh.biBitCount, bh.biCompression = 1, 32, 0
            self.bmp = self.w.CreateDIBSection(self.dc, byref(bi), 0, byref(self.bits), None, 0)
            self.old = self.w.SelectObject(self.dc, self.bmp)
            self.size = (wpx, hpx)
            self.n = wpx * hpx * 4
            self.zeros = bytes(self.n // 4)
            self.ffs = b'\xff' * (self.n // 4)
            self.inv = bytes(range(255, -1, -1))

        def font(self, face, px, weight):
            key = (face, px, weight)
            f = self.fonts.get(key)
            if f is None:
                if len(self.fonts) > 24:
                    self.drop_fonts()
                # height -px = em size in pixels (same as CSS font-size); quality 4 = ANTIALIASED (grayscale, no ClearType)
                f = self.fonts[key] = self.w.CreateFontW(-px, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, face)
            return f

        def drop_fonts(self):
            for f in self.fonts.values():
                self.w.DeleteObject(f)
            self.fonts = {}

        @staticmethod
        def cref(rgb):
            return rgb[0] | (rgb[1] << 8) | (rgb[2] << 16)

        @staticmethod
        def mix(rgb, a, under):
            return tuple(int(round(c * a + u * (1.0 - a))) for c, u in zip(rgb, under))

        def render(self, lay, texts, gpts, col, cfg, spec):
            w = self.w
            wpx, hpx = lay['w'], lay['h']
            self.ensure(wpx, hpx)
            face = spec['font'].get(cfg.get('font', 'mono'), spec['font']['mono'])['gdi']
            sc = lay['scale']
            bg = hex_rgb(col['bg'], (10, 12, 16))
            out = []
            for matte in (0, 255):
                c_.memset(self.bits, matte, self.n)
                under = (matte, matte, matte)
                panel = self.mix(bg, col['bg_alpha'], under)
                if col['panel'] and (col['bg_alpha'] > 0 or col['border_alpha'] > 0):
                    br = w.CreateSolidBrush(self.cref(panel))
                    pen = w.CreatePen(0, 1, self.cref(self.mix(hex_rgb(col['border']), col['border_alpha'], panel)))
                    ob, op = w.SelectObject(self.dc, br), w.SelectObject(self.dc, pen)
                    r = lay['radius'] * 2
                    w.RoundRect(self.dc, 0, 0, wpx, hpx, r, r)
                    w.SelectObject(self.dc, ob)
                    w.SelectObject(self.dc, op)
                    w.DeleteObject(br)
                    w.DeleteObject(pen)
                g = lay.get('graph')
                if g and gpts:
                    self._graph(g, gpts, col, panel, sc)
                w.SetBkMode(self.dc, 1)                      # TRANSPARENT
                for b, txt, rgb in texts:
                    st = spec['text'][b['style']]
                    w.SelectObject(self.dc, self.font(face, text_px(spec, b['style'], sc), st.get('weight', 400)))
                    w.SetTextCharacterExtra(self.dc, int(round(st.get('tracking', 0) * sc)))
                    fl = 0x20 | 0x4 | 0x800 | {'left': 0, 'center': 1, 'right': 2}.get(b['align'], 0)
                    if col['shadow_on']:
                        w.SetTextColor(self.dc, self.cref(hex_rgb(col.get('shadow', '#000000'), (0, 0, 0))))
                        rc = RECT(b['x'] + 1, b['y'] + 1, b['x'] + b['w'] + 1, b['y'] + b['h'] + 1)
                        w.DrawTextW(self.dc, txt, -1, byref(rc), fl)
                    w.SetTextColor(self.dc, self.cref(rgb))
                    rc = RECT(b['x'], b['y'], b['x'] + b['w'], b['y'] + b['h'])
                    w.DrawTextW(self.dc, txt, -1, byref(rc), fl)
                w.GdiFlush()
                out.append(bytearray(c_.string_at(self.bits, self.n)))
            blk, wht = out
            blk[3::4] = self.zeros
            wht[3::4] = self.ffs
            # white >= black in every byte, so one big-integer subtraction is a per-byte difference (no borrows)
            diff = (int.from_bytes(wht, 'little') - int.from_bytes(blk, 'little')).to_bytes(self.n, 'little')
            blk[3::4] = diff[1::4].translate(self.inv)    # alpha = 255 - (white - black); black = premultiplied color
            c_.memmove(self.bits, (c_.c_char * self.n).from_buffer(blk), self.n)

        def _graph(self, g, pts, col, panel, sc):
            w = self.w
            vals = [v for v in pts if v is not None]
            gx, gy, gw, gh = g['x'], g['y'], g['w'], g['h']
            grid = w.CreatePen(0, 1, self.cref(self.mix(hex_rgb(col.get('grid', '#ffffff')), 0.10, panel)))
            op = w.SelectObject(self.dc, grid)
            mid = (POINT * 2)(POINT(gx, gy + gh // 2), POINT(gx + gw, gy + gh // 2))
            w.Polyline(self.dc, mid, 2)
            w.SelectObject(self.dc, op)
            w.DeleteObject(grid)
            if len(vals) < 2:
                return
            vmax = max(vals) * 1.15
            n = len(pts)
            line = []
            for i, v in enumerate(pts):
                if v is None:
                    continue
                x = gx + int(round(i * (gw - 1) / float(max(1, n - 1))))
                y = gy + gh - 1 - int(round(min(1.0, v / vmax) * (gh - 2)))
                line.append(POINT(x, y))
            acc = hex_rgb(col['graph'])
            poly = line + [POINT(line[-1].x, gy + gh), POINT(line[0].x, gy + gh)]
            arr = (POINT * len(poly))(*poly)
            br = w.CreateSolidBrush(self.cref(self.mix(acc, spec_fill_alpha[0], panel)))
            ob, op = w.SelectObject(self.dc, br), w.SelectObject(self.dc, w.GetStockObject(8))   # NULL_PEN
            w.Polygon(self.dc, arr, len(poly))
            w.SelectObject(self.dc, ob)
            w.SelectObject(self.dc, op)
            w.DeleteObject(br)
            pen = w.CreatePen(0, max(1, int(round(sc))), self.cref(acc))
            op = w.SelectObject(self.dc, pen)
            larr = (POINT * len(line))(*line)
            w.Polyline(self.dc, larr, len(line))
            w.SelectObject(self.dc, op)
            w.DeleteObject(pen)

    spec_fill_alpha = [0.22]


# ---------------------------------------------------------------------------------------------- the app

class App(object):
    def __init__(self, run_path, headless=False, fake=False, max_s=None):
        self.run_path = run_path
        self.headless = headless or not IS_WIN
        self.fake = fake or self.headless
        self.max_s = max_s
        self.t0 = time.time()
        self.run_mtime = 0.0
        self.cmd_mtime = 0.0
        self.cmd_seq = None
        self.visible = True
        self.quit = False
        self.errors = collections.deque(maxlen=8)
        self.cpu_prev = None
        self.self_prev = None
        self.pm_prev = None
        self.cand_s = 0
        self.last = {}
        self.last_key = None
        self.pos = None
        self.pnames = {}
        self.fake_t = 0.0
        self.w = None
        self.nv = None
        self.hw = None
        self.pm = None
        self.fake_frames = Frames()
        self.load_run(force=True)
        self.rec = Recorder(self.paths['sessions'], self.paths.get('oc_state'))
        self.rec.MIN_AUTO_S = float(self.run.get('min_session_s', Recorder.MIN_AUTO_S))

    # ---- config / control files
    def load_run(self, force=False):
        try:
            m = os.stat(self.run_path).st_mtime
        except OSError:
            return
        if not force and m == self.run_mtime:
            return
        try:
            with open(self.run_path, 'r', encoding='utf-8') as f:
                run = json.load(f)
        except (OSError, ValueError):
            return
        self.run_mtime = m
        self.run = run
        self.cfg = run['config']
        self.spec = run['spec']
        self.lang = run.get('lang') or 'pt'
        self.paths = run['paths']
        self.games = set(x.lower() for x in run.get('games') or [])
        self.lay = layout(self.cfg, self.spec, self.lang)
        self.col = colors(self.cfg, self.spec)
        if IS_WIN:
            spec_fill_alpha[0] = float(self.spec['graph'].get('fill_alpha', 0.22))
        self.last_key = None
        self.pos = None
        if self.w is not None:
            self.register_hotkey()

    def check_cmd(self, now):
        p = self.paths.get('cmd')
        try:
            m = os.stat(p).st_mtime
        except (OSError, TypeError):
            return
        if m == self.cmd_mtime:
            return
        try:
            with open(p, 'r', encoding='utf-8') as f:
                cmd = json.load(f)
        except (OSError, ValueError):
            return
        self.cmd_mtime = m
        if cmd.get('seq') == self.cmd_seq:
            return
        first = self.cmd_seq is None and cmd.get('t', 0) < self.t0
        self.cmd_seq = cmd.get('seq')
        if first:
            return  # a command older than this process
        c = cmd.get('cmd')
        if c == 'session_start':
            if self.rec.active is not None:
                self.rec.stop(now)
            name, pid = self.fg_game(now)
            self.rec.start(name or (cmd.get('label') or 'manual'), pid, label=cmd.get('label'), source='manual',
                           auto=False, now=now)
            self.attach(pid)
        elif c == 'session_stop':
            self.end_session(now)
        elif c == 'hide':
            self.set_visible(False)
        elif c == 'show':
            self.set_visible(True)
        elif c == 'quit':
            self.quit = True

    # ---- sampling
    def foreground(self):
        if self.fake:
            self.fg_full = True
            return 4242, 'deadlock.exe'
        w = self.w
        hwnd = w.GetForegroundWindow()
        self.fg_full = False
        if not hwnd:
            return 0, ''
        pid = DWORD(0)
        w.GetWindowThreadProcessId(hwnd, byref(pid))
        pid = int(pid.value)
        rc = RECT()
        mi = MONITORINFO()
        mi.cbSize = sizeof(mi)
        mon = w.MonitorFromWindow(hwnd, 2)                                  # MONITOR_DEFAULTTONEAREST
        if w.GetWindowRect(hwnd, byref(rc)) and mon and w.GetMonitorInfoW(mon, byref(mi)):
            m = mi.rcMonitor
            area = max(1, (m.right - m.left) * (m.bottom - m.top))
            ix = max(0, min(rc.right, m.right) - max(rc.left, m.left))
            iy = max(0, min(rc.bottom, m.bottom) - max(rc.top, m.top))
            self.fg_full = ix * iy >= 0.95 * area
        a = self.pm.apps.get(pid) if self.pm else None
        if a:
            return pid, a[0]
        name = self.pnames.get(pid)
        if name is None:
            name = ''
            h = w.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                buf = c_.create_unicode_buffer(520)
                n = DWORD(520)
                if w.QueryFullProcessImageNameW(h, 0, buf, byref(n)):
                    name = os.path.basename(buf.value)
                w.CloseHandle(h)
            if len(self.pnames) > 64:
                self.pnames.clear()
            self.pnames[pid] = name
        return pid, name

    def frames_of(self, pid):
        if self.fake:
            return self.fake_frames
        return self.pm.stats.get(pid) if (self.pm and pid) else None

    def is_game(self, name):
        'Known game, or any other app that is not on the non-game list AND covers its whole monitor.'
        n = (name or '').lower()
        if not n or n in NOT_GAMES:
            return False
        return n in self.games or bool(getattr(self, 'fg_full', False))

    def fg_game(self, now):
        pid, name = self.foreground()
        st = self.frames_of(pid)
        if st is not None and st.live(now) and self.is_game(name):
            return name, pid
        return None, 0

    def attach(self, pid):
        if self.pm:
            self.pm.sess_pid = pid
        st = self.frames_of(pid)
        if st is not None:
            st.drain()
            st.collect = bool(pid)

    def cpu_util(self):
        if self.fake:
            return 38.0 + 9.0 * abs(math.sin(time.time() / 6.0))
        i, k, u = ULL(), ULL(), ULL()
        if not self.w.GetSystemTimes(byref(i), byref(k), byref(u)):
            return None
        cur = (i.value, k.value + u.value)
        prev, self.cpu_prev = self.cpu_prev, cur
        if prev is None or cur[1] <= prev[1]:
            return None
        return max(0.0, min(100.0, 100.0 * (1.0 - (cur[0] - prev[0]) / float(cur[1] - prev[1]))))

    def mem_gb(self):
        if self.fake:
            return 22.4
        m = MEMORYSTATUSEX()
        m.dwLength = sizeof(m)
        if self.w.GlobalMemoryStatusEx(byref(m)):
            return (m.ullTotalPhys - m.ullAvailPhys) / 1073741824.0
        return None

    def battery(self):
        if self.fake:
            return 100
        s = SYSTEM_POWER_STATUS()
        if self.w.GetSystemPowerStatus(byref(s)) and s.BatteryLifePercent <= 100 and not (s.BatteryFlag & 128):
            return int(s.BatteryLifePercent)
        return None

    def fake_feed(self, now):
        'Headless/dev: about 280 fps of synthetic frames, fed through the same Frames path as PresentMon.'
        if self.fake_t == 0.0:
            self.fake_t = now
        import random
        rnd = random.Random(int(now * 10))
        st = self.fake_frames
        while self.fake_t < now:
            ft = 1000.0 / (280.0 + 25.0 * math.sin(self.fake_t / 7.0)) * (1.0 + rnd.gauss(0, 0.05))
            if rnd.random() < 0.003:
                ft *= 2.8
            st.add(max(0.5, ft), 11.0 + rnd.random() * 2, now)
            self.fake_t += ft / 1000.0

    def sample(self, now):
        if self.fake:
            self.fake_feed(now)
        pid, name = self.foreground()
        if self.pm:
            self.pm.fg_pid = pid
        st = self.frames_of(pid)
        s = {'t': round(now, 3), 'process': name, 'pid': pid}
        if st is not None:
            s['fps'] = st.fps(now)
            s['fps_1low'] = st.low1(now, self.spec.get('low_window_s', 10))
            s['frametime'] = st.frametime(now)
            s['latency'] = st.latency(now)
        live = st is not None and st.live(now)
        if live:
            self.gpu_until = now + 15.0
        poll_gpu = live or now < getattr(self, 'gpu_until', self.t0 + 10.0) or self.rec.active is not None
        if self.fake:
            s.update({'gpu_temp': 74, 'gpu_util': 97, 'gpu_clock': 2475, 'gpu_mem_clock': 8001, 'gpu_power': 78.2,
                      'vram': 6.1, 'gpu_reasons': 4, 'cpu_temp': 86.0, 'cpu_clock': 4300.0, 'cpu_thr': 0})
        else:
            if self.nv is not None and poll_gpu:     # GPU idle on the desktop: do not wake the laptop dGPU
                s.update(self.nv.read())
            if self.hw is not None:
                s.update(self.hw.read(now))
        s['cpu_util'] = self.cpu_util()
        s['ram'] = self.mem_gb()
        s['battery'] = self.battery()
        s['time'] = time.strftime('%H:%M')
        self.last = s
        return s

    # ---- sessions
    def end_session(self, now):
        self.rec.stop(now)
        self.attach(0)

    def session_tick(self, now, s):
        name, pid = self.fg_game(now)
        fps = s.get('fps')
        self.cand_s = self.cand_s + 1 if (pid and fps and fps >= 20) else 0
        a = self.rec.active
        if a is None:
            if self.cfg.get('record_session', True) and self.cand_s >= 5:
                self.rec.start(name, pid, source='overlay', auto=True, now=now)
                self.attach(pid)
            return
        if not a['pid'] and self.cand_s >= 5:      # manual session started before the game
            a['pid'], a['game'] = pid, name
            self.attach(pid)
        st = self.frames_of(a['pid'])
        fts = st.drain() if st is not None else []
        srt = sorted(fts)
        rec = {'ts': round(now, 3), 'fps': round(len(fts) * 1000.0 / sum(fts), 1) if fts else None,
               'fps_1low_window': None, 'ft_p99': round(pctl(srt, 99.0), 3) if fts else None, 'frames': len(fts),
               'process': a['game']}
        if st is not None and fts:
            lo = st.low1(now, self.spec.get('low_window_s', 10))
            rec['fps_1low_window'] = round(lo, 1) if lo else None
        for k in ('gpu_util', 'gpu_temp', 'gpu_clock', 'gpu_mem_clock', 'gpu_power', 'vram', 'gpu_reasons',
                  'cpu_util', 'cpu_temp', 'cpu_clock', 'cpu_power', 'cpu_thr', 'ram', 'latency', 'battery'):
            v = s.get(k)
            rec[k] = round(v, 2) if isinstance(v, float) else v
        self.rec.add(rec, fts, now)
        if a['auto'] and now - a['last_frame'] > 60.0:
            self.end_session(now)

    # ---- drawing
    def texts(self, s):
        items = self.spec['items']
        out = []
        col = self.col
        for b in self.lay['boxes']:
            if b['role'] == 'value':
                it = items[b['item']]
                v = s.get(b['item'])
                role = value_role(it, v)
                out.append((b, fmt_value(it, v), hex_rgb(col.get(role, col['value']))))
            else:
                out.append((b, b.get('text', ''), hex_rgb(col.get(b['role'], col['label']))))
        return out

    def graph_pts(self, now, n=None):
        g = self.lay.get('graph')
        if not g:
            return None
        gc = self.cfg.get('graph') or {}
        st = self.frames_of(self.last.get('pid'))
        n = n or max(8, g['w'] // 2)
        if st is None:
            return [None] * n
        return st.graph(now, float(gc.get('seconds', 10)), n, gc.get('metric', 'frametime'))

    def draw(self, now, s):
        tx = self.texts(s)
        g = self.graph_pts(now)
        key = (tuple((t, c) for _b, t, c in tx), tuple(round(v, 1) if v else 0 for v in g) if g else None,
               self.lay['w'], self.lay['h'])
        if key == self.last_key:
            return
        self.last_key = key
        if self.headless:
            return
        self.ren.render(self.lay, tx, g, self.col, self.cfg, self.spec)
        self.present(force_pos=False)

    def place(self):
        cfg, lay = self.cfg, self.lay
        left, top, right, bottom = 0, 0, 1920, 1080
        if not self.headless:
            mon = self.w.MonitorFromWindow(self.w.GetForegroundWindow(), 1)    # MONITOR_DEFAULTTOPRIMARY
            mi = MONITORINFO()
            mi.cbSize = sizeof(mi)
            if mon and self.w.GetMonitorInfoW(mon, byref(mi)):
                r = mi.rcMonitor
                left, top, right, bottom = r.left, r.top, r.right, r.bottom
        m = int(self.spec.get('margin', 16))
        p = cfg.get('position', 'tl')
        if p == 'custom':
            x = left + min(max(0, int(cfg.get('x', 0))), max(0, right - left - lay['w']))
            y = top + min(max(0, int(cfg.get('y', 0))), max(0, bottom - top - lay['h']))
        else:
            x = right - lay['w'] - m if p in ('tr', 'br') else left + m
            y = bottom - lay['h'] - m if p in ('bl', 'br') else top + m
        return x, y

    def present(self, force_pos=False):
        w = self.w
        x, y = self.place()
        self.pos = (x, y)
        scr = w.GetDC(None)
        blend = BLENDFUNCTION(0, 0, int(round(max(0.2, min(1.0, self.col['opacity'])) * 255)), 1)   # AC_SRC_ALPHA
        w.UpdateLayeredWindow(self.hwnd, scr, byref(POINT(x, y)), byref(SIZE(self.lay['w'], self.lay['h'])), self.ren.dc,
                              byref(POINT(0, 0)), 0, byref(blend), 2)                                # ULW_ALPHA
        w.ReleaseDC(None, scr)

    def keep_on_top(self):
        x, y = self.place()
        if (x, y) != self.pos and self.last_key is not None:
            self.present()
        # HWND_TOPMOST; SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE|SWP_NOOWNERZORDER
        self.w.SetWindowPos(self.hwnd, MAXPTR, 0, 0, 0, 0, 0x2 | 0x1 | 0x10 | 0x200)

    def set_visible(self, on):
        self.visible = bool(on)
        if not self.headless:
            self.w.ShowWindow(self.hwnd, 4 if on else 0)                  # SW_SHOWNOACTIVATE / SW_HIDE
            if on:
                self.last_key = None

    def register_hotkey(self):
        if self.headless:
            return
        self.w.UnregisterHotKey(self.hwnd, 1)
        hk = parse_hotkey(self.cfg.get('hotkey'))
        self.hotkey_ok = bool(hk) and bool(self.w.RegisterHotKey(self.hwnd, 1, hk[0] | 0x4000, hk[1]))   # MOD_NOREPEAT

    # ---- status
    def proc_usage(self, now):
        if not IS_WIN:
            rss = None
            try:
                with open('/proc/self/status') as f:
                    for line in f:
                        if line.startswith('VmRSS:'):
                            rss = int(line.split()[1]) / 1024.0
            except OSError:
                pass
            t = os.times()
            cur = (now, t.user + t.system)
            prev, self.self_prev = self.self_prev, cur
            cpu = None if prev is None else 100.0 * (cur[1] - prev[1]) / max(1e-6, cur[0] - prev[0]) / (os.cpu_count() or 1)
            return rss, cpu, None
        w = self.w
        cur_h = w.GetCurrentProcess()

        def usage(h, prev):
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = sizeof(pmc)
            rss = pmc.WorkingSetSize / 1048576.0 if w.K32GetProcessMemoryInfo(h, byref(pmc), pmc.cb) else None
            a, b, kt, ut = ULL(), ULL(), ULL(), ULL()
            cpu = None
            cur = None
            if w.GetProcessTimes(h, byref(a), byref(b), byref(kt), byref(ut)):
                cur = (now, (kt.value + ut.value) / 1e7)
                if prev is not None:
                    cpu = 100.0 * (cur[1] - prev[1]) / max(1e-6, cur[0] - prev[0]) / (os.cpu_count() or 1)
            return rss, cpu, cur
        rss, cpu, self.self_prev = usage(cur_h, self.self_prev)
        pm = None
        if self.pm and self.pm.proc is not None and self.pm.proc.poll() is None:
            prss, pcpu, self.pm_prev = usage(int(self.pm.proc._handle), self.pm_prev)
            pm = {'rss_mb': round(prss, 1) if prss else None, 'cpu_pct': round(pcpu, 2) if pcpu is not None else None}
        return rss, cpu, pm

    def heartbeat(self, now, stopped=False):
        rss, cpu, pm = self.proc_usage(now)
        s = self.last
        pm_state = 'fake' if self.fake else (self.pm.poll_state(now) if self.pm else 'missing')
        hw_ok = self.fake or bool(self.hw and self.hw.idx and self.hw.idx.get('cpu_temp') is not None)
        notes = []
        if pm_state == 'missing':
            notes.append(note('PresentMon was not found: FPS, frame time and 1% low are off.',
                              'PresentMon não foi encontrado: FPS, frametime e 1% low ficam desligados.'))
        elif pm_state in ('failed', 'silent'):
            notes.append(note('PresentMon did not deliver frames (it needs Administrator, and NVIDIA FrameView must be closed).',
                              'O PresentMon não entregou quadros (precisa de Administrador, e o NVIDIA FrameView precisa estar fechado).'))
        if not hw_ok:
            notes.append(note('CPU temperature needs HWiNFO running with Settings > Shared Memory Support on '
                              '(the free version turns it off every 12 hours).',
                              'A temperatura da CPU precisa do HWiNFO aberto com Configurações > Shared Memory Support '
                              'ligado (a versão gratuita desliga a cada 12 horas).'))
        if not self.fake and not (self.nv and self.nv.ok):
            notes.append(note('NVML (nvml.dll from the NVIDIA driver) was not found: GPU values are off.',
                              'NVML (nvml.dll do driver NVIDIA) não foi encontrado: valores da GPU desligados.'))
        if not self.headless and not getattr(self, 'hotkey_ok', True):
            notes.append(note('The hotkey is taken by another program; pick another one.',
                              'O atalho já é usado por outro programa; escolha outro.'))
        a = self.rec.active
        st = {'pid': os.getpid(), 'since': self.t0, 't': now, 'running': not stopped, 'version': RT_VERSION,
              'rss_mb': round(rss, 1) if rss else None, 'cpu_pct': round(cpu, 2) if cpu is not None else None,
              'presentmon': pm, 'pm_state': pm_state,
              'fps_source': 'presentmon' if pm_state in ('running', 'fake') else 'none',
              'target_process': s.get('process') if s.get('fps') else None, 'target_pid': s.get('pid'),
              'sensors': {'gpu': 'nvml' if (self.fake or (self.nv and self.nv.ok)) else 'none',
                          'cpu_temp': 'hwinfo' if hw_ok else 'none'},
              'visible': self.visible, 'admin': bool(self.fake or (self.w and self.w.IsUserAnAdmin())),
              'session': ({'id': a['id'], 'game': a['game'], 'seconds': int(now - a['start']), 'source': a['source']}
                          if a else None),
              'notes': notes, 'errors': list(self.errors), 'sample': self.public_sample(now)}
        try:
            write_atomic(self.paths['status'], st)
        except OSError:
            pass

    def public_sample(self, now):
        s = dict(self.last)
        items = self.spec['items']
        s['text'] = dict((k, fmt_value(items[k], s.get(k))) for k in items)
        s['role'] = dict((k, value_role(items[k], s.get(k))) for k in items)
        g = self.graph_pts(now, 60)
        s['graph'] = [round(v, 2) if v else None for v in g] if g else None
        return s

    # ---- lifecycle
    def setup_win(self):
        w = self.w = win32()
        try:
            if w.SetProcessDpiAwarenessContext is None or not w.SetProcessDpiAwarenessContext(MAXPTR - 3):  # PER_MONITOR_AWARE_V2 (-4)
                w.SetProcessDPIAware()
        except Exception:
            pass
        c_.set_last_error(0)
        self.mutex = w.CreateMutexW(None, False, self.run.get('mutex') or 'Local\\VOLT_Overlay')
        if c_.get_last_error() == 183:                                        # ERROR_ALREADY_EXISTS
            return False
        self.ev = w.CreateEventW(None, True, False, self.run.get('event') or 'Local\\VOLT_Overlay_Stop')
        self._proc = WNDPROC(lambda h, m, wp, lp: w.DefWindowProcW(h, m, wp, lp))
        hinst = w.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = sizeof(wc)
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = 'VOLT_Overlay'
        w.RegisterClassExW(byref(wc))
        ex = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000   # LAYERED|TRANSPARENT|TOPMOST|TOOLWINDOW|NOACTIVATE
        self.hwnd = w.CreateWindowExW(ex, 'VOLT_Overlay', 'VOLT Overlay', 0x80000000, 0, 0, 1, 1, None, None, hinst, None)
        if not self.hwnd:
            return False
        self.ren = Renderer(w)
        self.register_hotkey()
        w.ShowWindow(self.hwnd, 4)
        self.nv = Nvml()
        self.hw = HwInfo(w)
        self.pm = PresentMonFeed(self.run.get('presentmon'), bool(self.run.get('presentmon_v1')), w)
        self.pm.start()       # at normal priority: its ETW consumer must not lose events under a full game load
        try:
            w.SetPriorityClass(w.GetCurrentProcess(), 0x4000)                 # BELOW_NORMAL_PRIORITY_CLASS
            if w.SetProcessInformation is not None:                          # EcoQoS: efficiency cores, low clocks
                ps = PROCESS_POWER_THROTTLING_STATE(1, 1, 1)
                w.SetProcessInformation(w.GetCurrentProcess(), 4, byref(ps), sizeof(ps))
        except Exception:
            pass
        return True

    def run_loop(self):
        if not self.headless:
            if not self.setup_win():
                return 1
        try:
            os.remove(self.paths['stop'])
        except OSError:
            pass
        msg = MSG() if not self.headless else None
        handles = (HANDLE * 1)(self.ev) if not self.headless else None
        next_tick = next_draw = time.time()
        last_hb = last_sess = last_top = 0.0
        while not self.quit:
            now = time.time()
            if self.headless:
                time.sleep(max(0.0, next_tick - now))
            else:
                wait = int(max(0.0, next_tick - now) * 1000)
                r = self.w.MsgWaitForMultipleObjects(1, handles, False, wait, 0x04FF)   # QS_ALLINPUT
                if r == 0:
                    break
                while self.w.PeekMessageW(byref(msg), None, 0, 0, 1):             # PM_REMOVE
                    if msg.message == 0x0312:                                     # WM_HOTKEY
                        self.set_visible(not self.visible)
                    elif msg.message == 0x0012:                                   # WM_QUIT
                        self.quit = True
                    else:
                        self.w.TranslateMessage(byref(msg))
                        self.w.DispatchMessageW(byref(msg))
            now = time.time()
            if now < next_tick:
                continue
            upd = max(0.25, min(2.0, self.cfg.get('update_ms', 500) / 1000.0))
            next_tick = now + min(upd, 1.0)
            try:
                if os.path.exists(self.paths['stop']):
                    break
                self.load_run()
                self.check_cmd(now)
                s = self.sample(now)
                if now - last_sess >= 1.0:
                    last_sess = now
                    self.session_tick(now, s)
                if self.visible and now >= next_draw:
                    next_draw = now + upd - 0.02
                    self.draw(now, s)
                if not self.headless and now - last_top >= 2.0:
                    last_top = now
                    self.keep_on_top()
                if now - last_hb >= 2.0:
                    last_hb = now
                    if self.pm:
                        self.pm.prune()
                    self.heartbeat(now)
            except Exception as e:
                self.errors.append('%s: %s' % (type(e).__name__, e))
            if self.max_s and now - self.t0 > self.max_s:
                break
        self.shutdown()
        return 0

    def shutdown(self):
        now = time.time()
        try:
            self.rec.stop(now)
        except Exception:
            pass
        if self.pm:
            self.pm.stop()
        if not self.headless and self.w is not None:
            try:
                self.w.UnregisterHotKey(self.hwnd, 1)
                self.w.DestroyWindow(self.hwnd)
            except Exception:
                pass
        self.heartbeat(now, stopped=True)


def main(argv):
    if not argv:
        print('usage: volt_overlay.py <run.json> [--headless] [--fake] [--seconds N]')
        return 2
    max_s = None
    if '--seconds' in argv:
        try:
            max_s = float(argv[argv.index('--seconds') + 1])
        except (IndexError, ValueError):
            max_s = None
    app = App(argv[0], headless='--headless' in argv, fake='--fake' in argv, max_s=max_s)
    return app.run_loop()


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
'''
