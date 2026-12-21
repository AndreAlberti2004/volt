# ===========================================================================
# MODULE 25_journal.py
# ===========================================================================
# -*- coding: utf-8 -*-
# MODULE 25_journal.py  [B2]
# Write-ahead journal of every change VOLT makes, the op layer (read / write / compare for each kind of setting),
# 3-way undo, restore point, reg export backups, the plain VOLT_RESTAURAR.cmd rescue script and the v2 import.
#
# Protocol per change (journal_apply_op):
#   read current ("before"; unreadable = abort)  ->  already at target? nothing journaled
#   -> append entry status "pending" (fsync)  ->  write  ->  read back  ->  append "applied" or "failed"
# Undo (3-way): current == what VOLT wrote -> write "before" back and verify; current == before -> already back;
# anything else -> "changed since VOLT": skipped with a message unless force=True. A failed revert keeps the entry.
# Nothing that VOLT did not change is ever reverted (only journaled entries are touched).

JOURNAL_FILE = os.path.join(PATHS["journal"], "journal.jsonl")
JOURNAL_SIM_FILE = os.path.join(PATHS["journal"], "sim_state.json")
JOURNAL_BACKUP_DIR = os.path.join(PATHS["journal"], "regbackup")
JOURNAL_RESCUE_CMD = os.path.join(DATA_DIR, "VOLT_RESTAURAR.cmd")
JOURNAL_SCHEMA = 3

_JR_LOCK = threading.RLock()
_JR = {"loaded": False, "entries": collections.OrderedDict(), "groups": collections.OrderedDict(), "seq": 0,
       "torn": 0, "bad_mid": 0, "legacy": None, "header": None, "recovered": False}
_JR_SIM = {"loaded": False, "data": {}}
_JR_CACHE = {}
_JR_CACHE_TTL = 15.0
_JR_SLOW_KINDS = ("nic_prop", "hp_perf", "hp_fanmax", "hiberfile", "bcd", "trim")
_JR_EXPORTED = set()
_JR_UNREAD = object()

JR_GPU_PREF_PATH = r"Software\Microsoft\DirectX\UserGpuPreferences"
JR_LAYERS_PATH = r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
JR_ADMIN_PROT = ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "TypeOfAdminApprovalMode")

# Services VOLT must never change (Windows Update, Store, Xbox, security, audio/Bluetooth, anti-cheat). S9/S10.
JR_SERVICE_DENY = set(s.lower() for s in (
    "wuauserv", "UsoSvc", "WaaSMedicSvc", "BITS", "DoSvc", "CryptSvc", "TrustedInstaller", "InstallService", "ClipSVC",
    "LicenseManager", "AppXSvc", "wlidsvc", "TokenBroker", "PushToInstall", "GamingServices", "GamingServicesNet",
    "XblAuthManager", "XblGameSave", "XboxNetApiSvc", "XboxGipSvc", "WinDefend", "mpssvc", "BFE", "wscsvc",
    "SecurityHealthService", "SgrmBroker", "WdNisSvc", "Sense", "EventLog", "RpcSs", "DcomLaunch", "WerSvc",
    "Audiosrv", "AudioEndpointBuilder", "bthserv", "BTAGService", "BthAvctpSvc", "DeviceAssociationService",
    "CDPSvc", "WpnService", "edgeupdate", "edgeupdatem", "vgc", "vgk", "BEService", "EasyAntiCheat",
    "EasyAntiCheat_EOS", "FACEIT", "FACEITService",
    # Q2: core services whose loss breaks logon, UAC elevation, networking, input, WSL or Windows Hello. Nothing in
    # VOLT's lists targets them; this is defense in depth against a future list or a typo.
    "Appinfo", "ProfSvc", "gpsvc", "Schedule", "Winmgmt", "PlugPlay", "Power", "SamSs", "LSM", "BrokerInfrastructure",
    "SystemEventsBroker", "CoreMessagingRegistrar", "StateRepository", "UserManager", "RpcEptMapper", "EventSystem",
    "Dhcp", "Dnscache", "nsi", "NlaSvc", "netprofm", "Wcmsvc", "KeyIso", "VaultSvc", "NgcSvc", "NgcCtnrSvc",
    "TextInputManagementService", "TabletInputService", "hidserv", "DeviceInstall", "TimeBrokerSvc",
    "LxssManager", "WSLService", "vmcompute", "HvHost", "NVDisplay.ContainerLocalSystem"))
JR_SERVICE_DENY_PREFIX = ("easyanticheat", "faceit", "beservice", "battleye", "vgc", "vgk", "windefend", "xbl", "xbox")

# Hard bans (S9 B2): never written by VOLT, whatever the caller asks.
JR_BANNED_REG = (
    (r"control\ci\config", "vulnerabledriverblocklistenable"),
    (r"session manager\memory management", "featuresettingsoverride"),
    (r"session manager\memory management", "featuresettingsoverridemask"),
    (r"session manager\kernel", "mitigationoptions"),
    (r"session manager\kernel", "mitigationauditoptions"),
    (r"deviceguard", "enablevirtualizationbasedsecurity"),
    (r"deviceguard\scenarios\kernelshadowstacks", "enabled"),
    (r"policies\microsoft\windows defender", ""),
    (r"policies\system", "enablelua"),
    (r"policies\system", "consentpromptbehavioradmin"),
)
JR_BCD_ALLOWED_DELETE = ("useplatformclock", "disabledynamictick", "useplatformtick", "tscsyncpolicy")
# Values whose "off" (0 or absent) turns Memory integrity / VBS off. Enforced in the journal itself (apply AND undo),
# not only by the catalog gate: FACEIT / Vanguard refuse to run without them (S9, DECISIONS 0).
JR_VBS_VALUES = ((r"deviceguard\scenarios\hypervisorenforcedcodeintegrity", "enabled"),
                 (r"deviceguard", "enablevirtualizationbasedsecurity"),
                 (r"deviceguard", "hypervisorenforcedcodeintegrity"))
_JR_GUID_RX = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

JR_SERVICE_START_ALIASES = {"auto": "automatic", "automatic": "automatic", "delayed": "automatic",
                            "delayed-auto": "automatic", "demand": "manual", "manual": "manual",
                            "disabled": "disabled", "boot": "boot", "system": "system"}

# Demo baseline: what a read returns on Linux / --demo when VOLT has not "written" the key in this simulation.
# Mirrors his laptop (v2 scan 2026-09-30 + DECISIONS section 0/7).
JR_DEMO_REG = {
    r"hklm\system\currentcontrolset\control\session manager\memory management\featuresettingsoverride": None,
    r"hklm\software\microsoft\windows nt\currentversion\multimedia\systemprofile\systemresponsiveness": (20, 4),
    r"hklm\software\microsoft\windows nt\currentversion\multimedia\systemprofile\networkthrottlingindex": (10, 4),
    r"hklm\system\currentcontrolset\control\prioritycontrol\win32priorityseparation": (2, 4),
    r"hklm\system\currentcontrolset\control\deviceguard\scenarios\hypervisorenforcedcodeintegrity\enabled": (1, 4),
    r"hkcu\system\gameconfigstore\gamedvr_enabled": (1, 4),
    r"hkcu\software\microsoft\windows\currentversion\gamedvr\appcaptureenabled": (1, 4),
    r"hkcu\control panel\desktop\windowmetrics\minanimate": ("1", 1),
    r"hkcu\software\microsoft\windows\currentversion\themes\personalize\enabletransparency": (1, 4),
    r"hkcu\software\microsoft\windows\currentversion\explorer\advanced\taskbaranimations": (1, 4),
    r"hkcu\software\microsoft\windows\currentversion\explorer\visualeffects\visualfxsetting": (0, 4),
}
JR_DEMO_POWER = {
    "36687f9e-e3a5-4dbf-b1dc-15eb381c6863": 25, "36687f9e-e3a5-4dbf-b1dc-15eb381c6864": 25,
    "893dee8e-2bef-41e0-89c6-b55d0929964c": 5, "893dee8e-2bef-41e0-89c6-b55d0929964d": 5,
}
JR_DEMO_SERVICES = {
    "DiagTrack": ("automatic", False, True, "Connected User Experiences and Telemetry"),
    "dmwappushservice": ("manual", True, False, "Device Management WAP Push message Routing Service"),
    "MapsBroker": ("automatic", True, False, "Downloaded Maps Manager"),
    "HpTouchpointAnalyticsService": ("automatic", False, True, "HP Insights Analytics"),
    "TrkWks": ("automatic", False, True, "Distributed Link Tracking Client"),
    "SysMain": ("automatic", False, True, "SysMain"),
    "WSearch": ("disabled", True, False, "Windows Search"),
    "PcaSvc": ("automatic", False, True, "Program Compatibility Assistant Service"),
    "HPAppHelperCap": ("automatic", False, True, "HP App Helper HSA Service"),
    "HPSysInfoCap": ("automatic", False, True, "HP System Info HSA Service"),
}


# ---------------------------------------------------------------------------
# Journal file: append-only JSONL, one event per line, fsync per line
# ---------------------------------------------------------------------------

def _jr_append(rec):
    """Append one event. If the file ends with a torn line (crash), start on a fresh line so nothing merges."""
    with _JR_LOCK:
        os.makedirs(PATHS["journal"], exist_ok=True)
        need_nl = False
        try:
            if os.path.getsize(JOURNAL_FILE) > 0:
                with open(JOURNAL_FILE, "rb") as f:
                    f.seek(-1, 2)
                    need_nl = f.read(1) != b"\n"
        except OSError:
            need_nl = False
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with open(JOURNAL_FILE, "a", encoding="utf-8", newline="\n") as f:
            if need_nl:
                # the previous write was cut (crash / power loss): close it and mark it, so readers know that
                # unreadable line is a torn write and not corruption in the middle of the journal
                f.write("\n" + json.dumps({"ev": "torn_repaired", "when": now_iso()}) + "\n")
            f.write(line + "\n")
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        _jr_fold(rec)


def _jr_fold(rec):
    ev = rec.get("ev")
    if ev == "header":
        _JR["header"] = rec
    elif ev == "group":
        _JR["groups"][rec.get("group")] = {k: v for k, v in rec.items() if k != "ev"}
    elif ev == "entry":
        e = dict(rec.get("entry") or {})
        if e.get("id"):
            _JR["entries"][e["id"]] = e
            _JR["seq"] = max(_JR["seq"], safe_int(e.get("seq"), 0) or 0)
    elif ev == "status":
        e = _JR["entries"].get(rec.get("id"))
        if e is not None:
            for k in ("status", "error"):
                if k in rec:
                    e[k] = rec[k]
            e.update(rec.get("extra") or {})
            e["updated"] = rec.get("when")
            hist = e.setdefault("history", [])
            hist.append({"when": rec.get("when"), "status": rec.get("status"), "result": rec.get("result")})
            if len(hist) > 20:
                del hist[:-20]
    elif ev == "legacy_import":
        _JR["legacy"] = {k: v for k, v in rec.items() if k != "ev"}


def _jr_load():
    with _JR_LOCK:
        if _JR["loaded"]:
            return
        _JR["loaded"] = True
        lines = []
        try:
            with open(JOURNAL_FILE, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().split("\n")
        except OSError:
            lines = []
        while lines and not lines[-1].strip():
            lines.pop()
        bad = None
        for i, raw in enumerate(lines):
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                if bad is not None:
                    _JR["bad_mid"] += 1
                bad = i
                continue
            if bad is not None:
                if isinstance(rec, dict) and rec.get("ev") == "torn_repaired":
                    _JR["torn"] += 1
                else:
                    _JR["bad_mid"] += 1
                    log("journal: unreadable line %d kept on disk and skipped" % (bad + 1), level="error")
                bad = None
            if isinstance(rec, dict):
                _jr_fold(rec)
        if bad is not None:
            _JR["torn"] += 1
            log("journal: ignored a torn last line (interrupted write)", level="warn")
        if _JR["header"] is None:
            try:
                _jr_append({"ev": "header", "schema": JOURNAL_SCHEMA, "volt": APP_VERSION, "created": now_iso(),
                            "machine": _jr_machine_id(), "demo": DEMO, "dry": DRY_RUN})
            except Exception:
                log_exc("journal header")
    try:
        journal_recover()
    except Exception:
        log_exc("journal recover")
    try:
        legacy_v2_import()
    except Exception:
        log_exc("legacy v2 import")


def _jr_machine_id():
    if not IS_WIN or DEMO:
        return "demo-machine"
    try:
        ok, v, _t = reg_read("HKLM", r"SOFTWARE\Microsoft\Cryptography", "MachineGuid")
        return str(v) if ok else None
    except Exception:
        return None


def journal_reload():
    """Forget the in-memory fold and read the file again (tests, CLI after another process wrote)."""
    with _JR_LOCK:
        _JR.update({"loaded": False, "entries": collections.OrderedDict(), "groups": collections.OrderedDict(),
                    "seq": 0, "torn": 0, "bad_mid": 0, "legacy": None, "header": None, "recovered": False})
        _JR_SIM["loaded"] = False
        _JR_CACHE.clear()
    _jr_load()


def journal_entries():
    """All entries (folded), oldest first. Copies, safe to modify."""
    _jr_load()
    with _JR_LOCK:
        return [copy.deepcopy(e) for e in _JR["entries"].values()]


def journal_get(entry_id):
    _jr_load()
    with _JR_LOCK:
        e = _JR["entries"].get(entry_id)
        return copy.deepcopy(e) if e else None


def journal_group_new(source, label_l=None):
    _jr_load()
    gid = "g%s_%s" % (ts_compact(), uuid.uuid4().hex[:6])
    _jr_append({"ev": "group", "group": gid, "when": now_iso(), "source": source, "label": label_l or L(source)})
    return gid


def _jr_new_id():
    with _JR_LOCK:
        _JR["seq"] += 1
        return _JR["seq"], "e%05d_%s" % (_JR["seq"], uuid.uuid4().hex[:4])


def _jr_status(entry_id, status, result=None, error=None, extra=None):
    rec = {"ev": "status", "id": entry_id, "status": status, "when": now_iso()}
    if result is not None:
        rec["result"] = result
    if error is not None:
        rec["error"] = error
    if extra:
        rec["extra"] = extra
    _jr_append(rec)


# ---------------------------------------------------------------------------
# Simulation store (DRY_RUN): every write lands here, reads check it first
# ---------------------------------------------------------------------------

def _jr_sim():
    with _JR_LOCK:
        if not _JR_SIM["loaded"]:
            _JR_SIM["data"] = read_json(JOURNAL_SIM_FILE, {}) or {}
            _JR_SIM["loaded"] = True
        return _JR_SIM["data"]


def _jr_sim_set(key, value):
    with _JR_LOCK:
        d = _jr_sim()
        d[key] = value
        try:
            write_json(JOURNAL_SIM_FILE, d)
        except Exception:
            log_exc("sim state write")


# ---------------------------------------------------------------------------
# Op layer: key, read, write, compare, format for each kind
# ---------------------------------------------------------------------------

def _jr_key(kind, op):
    if kind == "reg":
        return ("reg:%s\\%s\\%s" % (op["hive"], op["path"], op["name"])).lower()
    if kind == "reg_pair":
        return ("pair:%s\\%s\\%s|%s" % (op["hive"], op["path"], op["name"], op["pair"])).lower()
    if kind == "reg_token":
        return ("token:%s\\%s\\%s|%s" % (op["hive"], op["path"], op["name"], op["token"])).lower()
    if kind == "power_index":
        return ("pidx:%s|%s|%s|%s" % (op.get("scheme"), op["sub"], op["setting"], "ac" if op.get("ac", True) else "dc")).lower()
    if kind == "service":
        return "svc:" + op["name"].lower()
    if kind == "startup":
        return "startup:" + str(op["id"])
    if kind == "nic_prop":
        return "nic:" + op["keyword"].lower()
    if kind == "display_hz":
        return "display:" + str(op.get("device")).lower()
    if kind == "bcd":
        return "bcd:" + op["name"].lower()
    return kind


def _jr_needs_admin(kind, op):
    if kind in ("reg", "reg_pair", "reg_token"):
        return op.get("hive", "HKLM").upper() != "HKCU"
    if kind == "startup":
        sid = str(op.get("id", ""))
        return ":HKLM" in sid.upper() or sid.lower().startswith(("task:", "folder:common"))
    return kind not in ("mouse_epp", "timer_pin", "display_hz")


def _jr_is_hkcu(kind, op):
    if kind in ("reg", "reg_pair", "reg_token"):
        return op.get("hive", "").upper() == "HKCU"
    if kind == "startup":
        sid = str(op.get("id", ""))
        return ":HKCU" in sid.upper() or sid.lower().startswith(("uwp:", "folder:user"))
    return kind == "mouse_epp"


def _jr_pairs_parse(s):
    out = []
    for part in str(s or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            out.append([k.strip(), v.strip()])
        else:
            out.append([part, ""])
    return out


def _jr_pairs_join(pairs):
    return "".join("%s=%s;" % (k, v) for k, v in pairs)


def _jr_pair_get(s, pair):
    for k, v in _jr_pairs_parse(s):
        if k.lower() == pair.lower():
            return v
    return None


def _jr_pair_set(s, pair, value):
    """Set (value str) or remove (None) one pair, keep every other pair and their order."""
    pairs = _jr_pairs_parse(s)
    done = False
    out = []
    for k, v in pairs:
        if k.lower() == pair.lower():
            if value is not None and not done:
                out.append([k, str(value)])
                done = True
            continue
        out.append([k, v])
    if value is not None and not done:
        out.append([pair, str(value)])
    return _jr_pairs_join(out)


def _jr_tokens_has(s, token):
    return token.upper() in [t.upper() for t in str(s or "").split()]


def _jr_tokens_set(s, token, on):
    toks = [t for t in str(s or "").split() if t != "~"]
    toks = [t for t in toks if t.upper() != token.upper()]
    if on:
        toks.append(token)
    return ("~ " + " ".join(toks)) if toks else ""


def _jr_reg_value(exists, value, rtype, key=None):
    if not exists:
        return {"exists": False, "value": None, "type": None, "key": key}
    if isinstance(value, (bytes, bytearray)):
        return {"exists": True, "b64": base64.b64encode(bytes(value)).decode("ascii"), "value": None, "type": rtype}
    if isinstance(value, list):
        value = [str(x) for x in value]
    return {"exists": True, "value": value, "type": rtype}


def _jr_demo_reg(hive, path, name):
    full = ("%s\\%s\\%s" % (hive, path, name)).lower()
    if full in JR_DEMO_REG:
        v = JR_DEMO_REG[full]
        if v is None:
            return _jr_reg_value(False, None, None, True)
        return _jr_reg_value(True, v[0], v[1])
    return _jr_reg_value(False, None, None, True)


def _jr_read_reg_full(hive, path, name):
    """(ok, value-dict) for the whole registry value, honoring the DRY_RUN overlay."""
    key = ("reg:%s\\%s\\%s" % (hive, path, name)).lower()
    if DRY_RUN:
        sim = _jr_sim()
        if key in sim:
            return True, sim[key]
    if DEMO or not IS_WIN:
        return True, _jr_demo_reg(hive, path, name)
    try:
        exists, value, rtype = reg_read(hive, path, name)
        kx = None
        if not exists:
            try:
                kx = bool(reg_key_exists(hive, path))
            except Exception:
                kx = None
        return True, _jr_reg_value(exists, value, rtype, kx)
    except Exception as e:
        log("journal read reg %s\\%s\\%s failed: %s" % (hive, path, name, e), level="warn")
        return False, None


def _jr_write_reg_full(hive, path, name, val, created_key=False):
    """Write or delete one registry value (val dict). DRY_RUN -> overlay. Returns (ok, err)."""
    key = ("reg:%s\\%s\\%s" % (hive, path, name)).lower()
    if DRY_RUN:
        v = dict(val)
        if not v.get("exists"):
            v = {"exists": False, "value": None, "type": None, "key": v.get("key", True)}
        _jr_sim_set(key, v)
        return True, ""
    try:
        if val.get("exists"):
            data = val.get("value")
            if val.get("b64") is not None:
                data = base64.b64decode(val["b64"])
            rtype = val.get("type")
            if rtype is None:  # explicit check: REG_NONE is 0 and must not become REG_DWORD
                rtype = 4
            ok = reg_write(hive, path, name, data, rtype)
            if ok is False:
                return False, "reg_write returned False"
        else:
            ok = reg_delete_value(hive, path, name)
            if ok is False:
                return False, "reg_delete_value returned False"
            if created_key:
                _jr_reg_delete_empty_key(hive, path)
        return True, ""
    except Exception as e:
        return False, "%s" % e


def _jr_reg_delete_empty_key(hive, path):
    """Delete a key VOLT created, only when it is empty (no values, no subkeys)."""
    if DRY_RUN or not IS_WIN or winreg is None or hive.upper() != "HKLM":
        return False  # HKCU keys are left alone (the elevated process may not see the user's hive the same way)
    try:
        root = winreg.HKEY_LOCAL_MACHINE
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
            nsub, nval, _ts = winreg.QueryInfoKey(k)
        if nsub == 0 and nval == 0:
            winreg.DeleteKeyEx(root, path, getattr(winreg, "KEY_WOW64_64KEY", 0), 0)
            log("journal: removed empty key VOLT had created: %s\\%s" % (hive, path))
            return True
    except Exception as e:
        log("journal: empty key cleanup skipped %s\\%s: %s" % (hive, path, e), level="warn")
    return False


def _jr_read(kind, op, use_cache=True):
    """Current value of one op target. Returns (ok, value). ok False = unreadable (never treated as absent)."""
    key = _jr_key(kind, op)
    if use_cache and kind in _JR_SLOW_KINDS:
        c = _JR_CACHE.get(key)
        if c and time.time() - c[0] < _JR_CACHE_TTL:
            return c[1]
    if not use_cache:
        try:
            _FIX_CACHE.pop({"nic_prop": "nic", "hp_perf": "hp_probe", "hp_fanmax": "hp_probe"}.get(kind, ""), None)
        except Exception:
            pass
    try:
        res = _jr_read_raw(kind, op, key)
    except Exception as e:
        log("journal read %s failed: %s" % (key, e), level="warn")
        res = (False, None)
    if kind in _JR_SLOW_KINDS and res[0]:
        _JR_CACHE[key] = (time.time(), res)
    return res


def _jr_read_raw(kind, op, key):
    if kind == "reg":
        return _jr_read_reg_full(op["hive"], op["path"], op["name"])
    if kind == "reg_pair":
        ok, v = _jr_read_reg_full(op["hive"], op["path"], op["name"])
        if not ok:
            return False, None
        if not v.get("exists"):
            return True, None
        if not isinstance(v.get("value"), str):
            return False, None
        return True, _jr_pair_get(v["value"], op["pair"])
    if kind == "reg_token":
        ok, v = _jr_read_reg_full(op["hive"], op["path"], op["name"])
        if not ok:
            return False, None
        if not v.get("exists"):
            return True, False
        return True, _jr_tokens_has(v.get("value"), op["token"])
    if DRY_RUN:
        sim = _jr_sim()
        if key in sim:
            return True, sim[key]
    if DEMO or not IS_WIN:
        return True, _jr_demo_value(kind, op)
    return _jr_real_read(kind, op)


def _jr_demo_value(kind, op):
    if kind == "power_index":
        return JR_DEMO_POWER.get(str(op.get("setting")).lower())
    if kind == "power_overlay":
        return "best_performance"
    if kind == "service":
        d = JR_DEMO_SERVICES.get(op["name"])
        if not d:
            return {"exists": False}
        return {"exists": True, "start": d[0], "delayed": d[1], "running": d[2], "display": d[3]}
    if kind == "startup":
        for e in fix_startup_list():
            if e.get("id") == op["id"]:
                return {"enabled": bool(e.get("enabled")), "raw": None}
        return {"enabled": None, "raw": None}
    if kind == "hiberfile":
        return {"enabled": True, "type": "full", "size": 17051308032}
    if kind == "mouse_epp":
        return True
    if kind == "nic_prop":
        return {"*eee": "1", "enablegreenethernet": "1"}.get(op["keyword"].lower())
    if kind == "hp_perf":
        return {"thermal": "default", "ctgp": 0, "ppab": 1}
    if kind == "hp_fanmax":
        return False
    if kind == "timer_pin":
        return {"pinned": False}
    if kind == "display_hz":
        for d in fix_displays():
            if str(d.get("device")).lower() == str(op.get("device")).lower():
                return safe_int(d.get("hz"))
        return None
    if kind == "trim":
        return True
    if kind == "bcd":
        return {"present": False, "value": None}
    return None


def _jr_real_read(kind, op):
    if kind == "power_index":
        v = power_read_index(op["scheme"], op["sub"], op["setting"], ac=op.get("ac", True))
        return (v is not None), v
    if kind == "power_overlay":
        d = power_overlay_get() or {}
        k = d.get("key") or d.get("guid")
        return (k is not None), k
    if kind == "service":
        i = service_info(op["name"]) or {}
        if not i or not i.get("exists", True):
            return True, {"exists": False}
        start = JR_SERVICE_START_ALIASES.get(str(i.get("start") or "").lower(), i.get("start"))
        return True, {"exists": True, "start": start, "delayed": bool(i.get("delayed")),
                      "running": str(i.get("status") or "").lower() == "running", "display": i.get("display")}
    if kind == "startup":
        for e in startup_entries() or []:
            if e.get("id") == op["id"]:
                raw = None
                try:
                    raw = startup_raw_get(op["id"])
                except Exception:
                    raw = None
                live = _jr_startup_enabled(e.get("kind"), raw)  # the probe list may be cached; raw is live
                return True, {"enabled": bool(e.get("enabled")) if live is None else live, "raw": raw}
        return True, {"enabled": None, "raw": None}
    if kind == "mouse_epp":
        v = mouse_epp_get()
        return (v is not None), v
    if kind == "display_hz":
        for d in display_paths() or []:
            if str(d.get("device")).lower() == str(op.get("device")).lower():
                return True, safe_int(d.get("hz"))
        return True, None
    if kind == "trim":
        v = trim_enabled()
        return (v is not None), v
    if kind == "bcd":
        for it in leftovers_scan() or []:
            if str(it.get("id", "")).lower().endswith(op["name"].lower()):
                return True, {"present": bool(it.get("found")), "value": it.get("value")}
        return True, {"present": False, "value": None}
    if kind in ("hiberfile", "nic_prop", "hp_perf", "hp_fanmax", "timer_pin"):
        return fix_special_read(kind, op)
    return False, None


def _jr_startup_enabled(kind, raw):
    """Enabled flag from the live raw state (StartupApproved bytes: bit 0 of the first byte set = disabled;
    UWP State 2/4 = enabled; task bool). None when it cannot be told."""
    try:
        if kind in ("run", "folder"):
            if raw is None:
                return True
            return not (int(list(raw)[0]) & 1)
        if kind == "uwp":
            return None if raw is None else int(raw) in (2, 4)
        if kind == "task":
            return None if raw is None else bool(raw)
    except Exception:
        return None
    return None


def _jr_write(kind, op, value, before=None):
    """Make the system hold `value`. Returns (ok, err_text). DRY_RUN -> simulation only."""
    key = _jr_key(kind, op)
    _JR_CACHE.pop(key, None)
    if kind == "reg":
        # deleting a value whose key did not exist before VOLT: remove the key too if it is now empty
        created = not value.get("exists") and value.get("key") is False
        return _jr_write_reg_full(op["hive"], op["path"], op["name"], value, created_key=created)
    if kind in ("reg_pair", "reg_token"):
        ok, full = _jr_read_reg_full(op["hive"], op["path"], op["name"])
        if not ok:
            return False, "could not read the current string"
        cur = full.get("value") if full.get("exists") and isinstance(full.get("value"), str) else ""
        if kind == "reg_pair":
            new = _jr_pair_set(cur, op["pair"], value)
        else:
            new = _jr_tokens_set(cur, op["token"], bool(value))
        if new:
            return _jr_write_reg_full(op["hive"], op["path"], op["name"], {"exists": True, "value": new, "type": 1})
        return _jr_write_reg_full(op["hive"], op["path"], op["name"], {"exists": False})
    if kind == "trim" and not isinstance(value, bool):
        # an unknown original (VOLT 2 backup without orig.enabled) must never be written as "TRIM off"
        return False, "TRIM target unknown; left as is"
    if DRY_RUN:
        sv = value
        if kind == "service" and isinstance(value, dict):
            sv = dict(before or {}, **value)
            sv["exists"] = True
            if "running" in value:
                sv["running"] = value["running"]
        if kind == "startup" and isinstance(value, dict):
            sv = {"enabled": value.get("enabled"), "raw": value.get("raw")}
        if kind == "hiberfile" and isinstance(value, dict):
            sv = dict(value)
            if sv.get("enabled"):
                size = (before or {}).get("size") or 17051308032
                full_size = size * 2 if (before or {}).get("type") == "reduced" else size
                sv["size"] = full_size if sv.get("type") == "full" else int(full_size / 2)
            else:
                sv["size"] = 0
        _jr_sim_set(key, sv)
        return True, ""
    try:
        if kind == "power_index":
            ok = power_write_index(op["scheme"], op["sub"], op["setting"], int(value), ac=op.get("ac", True))
            return bool(ok), "" if ok else "power_write_index failed"
        if kind == "power_overlay":
            ok = power_overlay_set(value)
            return bool(ok), "" if ok else "power_overlay_set failed"
        if kind == "service":
            ok = service_set_start(op["name"], value.get("start"), delayed=value.get("delayed"))
            if not ok:
                return False, "service_set_start failed"
            if value.get("running") is False:
                service_stop(op["name"])
            elif value.get("running") is True:
                service_start(op["name"])
            return True, ""
        if kind == "startup":
            if value.get("raw") is not None:
                ok = startup_raw_set(op["id"], value["raw"])
            else:
                ok = startup_enable(op["id"], bool(value.get("enabled")))
            return bool(ok), "" if ok else "startup change failed"
        if kind == "mouse_epp":
            ok = mouse_epp_set(bool(value))
            return bool(ok), "" if ok else "mouse_epp_set failed"
        if kind == "display_hz":
            ok = display_set_hz(op["device"], int(value))
            return bool(ok), "" if ok else "display_set_hz failed"
        if kind == "trim":
            rc, out, err = run([sys_exe("fsutil"), "behavior", "set", "DisableDeleteNotify", "0" if value else "1"])
            return rc == 0, (err or out or "")[:200]
        if kind == "bcd":
            if value.get("present"):
                return False, "VOLT never sets boot options"
            if op["name"].lower() not in JR_BCD_ALLOWED_DELETE:
                return False, "boot option not on the allowed list"
            rc, out, err = run([sys_exe("bcdedit"), "/deletevalue", "{current}", op["name"]])
            return rc == 0, (err or out or "")[:200]
        if kind in ("hiberfile", "nic_prop", "hp_perf", "hp_fanmax", "timer_pin"):
            return fix_special_write(kind, op, value, before)
    except Exception as e:
        return False, "%s" % e
    return False, "unknown kind %s" % kind


def _jr_eq(kind, a, b):
    """Is current value a the same as b for this kind (what matters for 3-way decisions)."""
    if a is _JR_UNREAD or b is _JR_UNREAD:
        return False
    if kind == "reg":
        a = a or {"exists": False}
        b = b or {"exists": False}
        if bool(a.get("exists")) != bool(b.get("exists")):
            return False
        if not a.get("exists"):
            return True
        if a.get("b64") is not None or b.get("b64") is not None:
            return a.get("b64") == b.get("b64")
        if a.get("type") is not None and b.get("type") is not None and a.get("type") != b.get("type"):
            if not ({a.get("type"), b.get("type")} <= {1, 2}):
                return False
        return str(a.get("value")).strip().lower() == str(b.get("value")).strip().lower()
    if kind in ("reg_pair", "nic_prop", "power_overlay"):
        if a is None or b is None:
            return a is None and b is None
        return str(a).strip().lower() == str(b).strip().lower()
    if kind in ("reg_token", "mouse_epp", "trim", "hp_fanmax"):
        return bool(a) == bool(b) and a is not None and b is not None
    if kind in ("power_index", "display_hz"):
        return a is not None and b is not None and safe_int(a) == safe_int(b)
    if kind == "service":
        a = a or {}
        b = b or {}
        if a.get("exists") is False or b.get("exists") is False:
            return a.get("exists") is False and b.get("exists") is False
        if a.get("start") != b.get("start"):
            return False
        if a.get("start") == "automatic" and "delayed" in a and "delayed" in b:
            return bool(a.get("delayed")) == bool(b.get("delayed"))
        return True
    if kind == "startup":
        return (a or {}).get("enabled") is not None and (a or {}).get("enabled") == (b or {}).get("enabled")
    if kind == "hiberfile":
        a = a or {}
        b = b or {}
        if bool(a.get("enabled")) != bool(b.get("enabled")):
            return False
        return (not a.get("enabled")) or a.get("type") == b.get("type")
    if kind == "hp_perf":
        a = a or {}
        b = b or {}
        return all(a.get(k) == b.get(k) for k in ("thermal", "ctgp", "ppab"))
    if kind == "timer_pin":
        return bool((a or {}).get("pinned")) == bool((b or {}).get("pinned"))
    if kind == "bcd":
        return bool((a or {}).get("present")) == bool((b or {}).get("present"))
    return a == b


def journal_fmt_value(kind, op, value):
    """Human text (L) for a value of this kind, used in the catalog params table and the journal view."""
    off_l = L("off", "desligado")
    on_l = L("on", "ligado")
    if value is _JR_UNREAD:
        return L("unreadable", "ilegível")
    if kind == "reg":
        v = value or {}
        if not v.get("exists"):
            return L("not set (Windows default)", "não definido (padrão do Windows)")
        if v.get("b64") is not None:
            return L("binary data", "dados binários")
        return L("%s" % (v.get("value"),))
    if kind == "reg_pair":
        if value is None:
            return L("not set", "não definido")
        return L("%s=%s" % (op.get("pair"), value))
    if kind in ("reg_token", "trim"):
        return on_l if value else off_l
    if kind == "mouse_epp":
        if value is None:
            return L("unknown", "desconhecido")
        return on_l if value else off_l
    if kind == "power_index":
        return L("not readable", "não lido") if value is None else L("%s" % value)
    if kind == "power_overlay":
        names = {"best_performance": L("Best performance", "Melhor desempenho"),
                 "better_performance": L("Balanced (better performance)", "Equilibrado (melhor desempenho)"),
                 "balanced": L("Balanced", "Equilibrado"),
                 "best_efficiency": L("Best power efficiency", "Melhor eficiência de energia")}
        return names.get(value, L(str(value)))
    if kind == "service":
        v = value or {}
        if v.get("exists") is False:
            return L("not installed", "não instalado")
        st = {"automatic": L("Automatic", "Automático"), "manual": L("Manual", "Manual"),
              "disabled": L("Disabled", "Desativado")}.get(v.get("start"), L(str(v.get("start"))))
        if v.get("start") == "automatic" and v.get("delayed"):
            st = L(st["en"] + " (delayed)", st["pt"] + " (atrasado)")
        return st
    if kind == "startup":
        en = (value or {}).get("enabled")
        if en is None:
            return L("not found", "não encontrado")
        return L("starts with Windows", "abre com o Windows") if en else L("does not start", "não abre sozinho")
    if kind == "hiberfile":
        v = value or {}
        if not v.get("enabled"):
            return L("hibernation off (no file)", "hibernação desligada (sem arquivo)")
        size = v.get("size")
        gb = ("%.1f GB" % (size / 1e9)) if size else "?"
        t = v.get("type") or "?"
        return L("on, %s file (%s)" % (t, gb), "ligada, arquivo %s (%s)" % ({"full": "completo", "reduced": "reduzido"}.get(t, t), gb.replace(".", ",")))
    if kind == "nic_prop":
        if value is None:
            return L("not offered by this driver", "o driver não oferece")
        return on_l if str(value) not in ("0", "") else off_l
    if kind == "hp_perf":
        v = value or {}
        th = {"performance": L("Performance", "Desempenho"), "default": L("Default", "Padrão")}.get(v.get("thermal"), L(str(v.get("thermal"))))
        return L("%s, GPU boost %s" % (th["en"], "on" if v.get("ctgp") else "off"),
                 "%s, boost da GPU %s" % (th["pt"], "ligado" if v.get("ctgp") else "desligado"))
    if kind == "hp_fanmax":
        return L("maximum", "máximo") if value else L("automatic", "automático")
    if kind == "timer_pin":
        v = value or {}
        if not v.get("pinned"):
            return L("not pinned (Windows decides)", "sem fixar (o Windows decide)")
        ms = v.get("actual_ms")
        return L("pinned at %s ms" % (ms if ms else "0.5"), "fixado em %s ms" % (str(ms if ms else "0.5").replace(".", ",")))
    if kind == "display_hz":
        return L("%s Hz" % value) if value else L("unknown", "desconhecido")
    if kind == "bcd":
        v = value or {}
        return L("set (%s)" % v.get("value"), "definido (%s)" % v.get("value")) if v.get("present") else L("not set", "não definido")
    return L(json.dumps(value, default=str)[:80])


def journal_target_text(kind, op):
    """Short technical location of an op (shown in the journal and the params table)."""
    if kind in ("reg", "reg_pair", "reg_token"):
        extra = ""
        if kind == "reg_pair":
            extra = " [%s]" % op["pair"]
        elif kind == "reg_token":
            extra = " [%s]" % op["token"]
        return "%s\\%s\\%s%s" % (op["hive"], op["path"], op["name"], extra)
    if kind == "power_index":
        return "powercfg %s %s %s (%s)" % (op.get("scheme"), op.get("alias") or op["sub"], op.get("alias_setting") or op["setting"],
                                           "AC" if op.get("ac", True) else "DC")
    if kind == "power_overlay":
        return "Power mode (AC)"
    if kind == "service":
        return "service %s" % op["name"]
    if kind == "startup":
        return "startup %s" % (op.get("name") or op["id"])
    if kind == "nic_prop":
        return "NIC %s %s" % (op.get("nic") or "", op["keyword"])
    if kind == "display_hz":
        return "display %s" % op.get("device")
    if kind == "bcd":
        return "bcdedit {current} %s" % op["name"]
    return {"hiberfile": "powercfg /hibernate", "mouse_epp": "SPI_SETMOUSE (Enhance pointer precision)",
            "hp_perf": "HP WMI BIOS 0x1A/0x22", "hp_fanmax": "HP WMI BIOS 0x27", "timer_pin": "NtSetTimerResolution (helper)",
            "trim": "fsutil DisableDeleteNotify"}.get(kind, kind)


# ---------------------------------------------------------------------------
# Guards: admin, Administrator protection, hard bans, service deny-list
# ---------------------------------------------------------------------------

def _jr_is_admin():
    try:
        return bool(ADMIN)
    except Exception:
        return False


def journal_admin_protection():
    """True when Windows 'Administrator protection' is on: elevated HKCU writes would land in a hidden admin profile."""
    try:
        ok, v = _jr_read_reg_full(*JR_ADMIN_PROT)
        return bool(ok and v.get("exists") and safe_int(v.get("value")) == 2)
    except Exception:
        return False


def _jr_banned(kind, op, after):
    """Bilingual reason when this change is on VOLT's never-do list, else None."""
    if kind in ("reg", "reg_pair", "reg_token"):
        path = op.get("path", "").lower()
        name = op.get("name", "").lower()
        restoring_default = kind == "reg" and not (after or {}).get("exists") and op.get("allow_delete_banned")
        for p, n in JR_BANNED_REG:
            if p in path and (not n or n == name) and not restoring_default:
                return L("VOLT never changes this setting (security or anti-cheat red line): %s" % op.get("name"),
                         "O VOLT nunca mexe nesta configuração (linha vermelha de segurança ou anti-cheat): %s" % op.get("name"))
    if kind == "service":
        n = op["name"].lower()
        if n in JR_SERVICE_DENY or n.startswith(JR_SERVICE_DENY_PREFIX):
            return L("VOLT never changes the service %s (Windows Update, Store, Xbox, security or anti-cheat)." % op["name"],
                     "O VOLT nunca mexe no serviço %s (Windows Update, Loja, Xbox, segurança ou anti-cheat)." % op["name"])
    if kind == "bcd":
        if (after or {}).get("present") or op["name"].lower() not in JR_BCD_ALLOWED_DELETE:
            return L("VOLT never sets boot (bcdedit) options.", "O VOLT nunca define opções de boot (bcdedit).")
    return None


def _jr_vbs_off(kind, op, val):
    """True when writing `val` would turn Memory integrity / VBS off (value 0, or the value deleted)."""
    if kind != "reg":
        return False
    path = str(op.get("path", "")).lower()
    name = str(op.get("name", "")).lower()
    if not any(p in path and n == name for p, n in JR_VBS_VALUES):
        return False
    v = val or {}
    if not v.get("exists"):
        return True
    return safe_int(v.get("value"), 1) == 0


def journal_ac_needs_vbs():
    """(needs, names). True when FACEIT / Vanguard is installed or declared, or when VOLT could not check
    (unknown counts as present). Same rule as the catalog gate; used by the journal so no caller can bypass it."""
    names = []
    try:
        declared = settings_get("anticheat_declared", None)
    except Exception:
        declared = None
    if declared is None:
        declared = ["faceit"]  # never answered yet: he plays FACEIT (CONTEXT)
    for d in declared or []:
        n = {"faceit": "FACEIT", "vanguard": "Riot Vanguard"}.get(str(d).lower())
        if n and n not in names:
            names.append(n)
    try:
        acs = detect_anticheat()
    except Exception:
        log_exc("detect_anticheat (journal guard)")
        acs = None
    if not isinstance(acs, list):
        if IS_WIN and not DEMO:
            names.append("FACEIT/Vanguard (not verified)")
    else:
        for a in acs:
            if isinstance(a, dict) and (a.get("present") or a.get("declared")) and a.get("needs_vbs"):
                n = a.get("name") or a.get("id")
                if n and n not in names:
                    names.append(n)
    return bool(names), " / ".join(names)


def _jr_vbs_refusal(names):
    return L("VOLT keeps Memory integrity / VBS on: %s requires it." % names,
             "O VOLT mantém a Integridade de memória / VBS ligada: %s exige." % names)


def _jr_revert_block(kind, op, restore_to):
    """Bilingual reason when putting `restore_to` back would cross a red line (re-writing a banned value removed as
    a leftover, or turning Memory integrity off under FACEIT / Vanguard), else None."""
    if kind in ("reg", "reg_pair", "reg_token", "bcd"):
        why = _jr_banned(kind, op, restore_to)
        if why:
            return L(why["en"] + " Not put back on purpose; set it by hand only if you really need it.",
                     why["pt"] + " Não foi recolocado de propósito; ajuste à mão só se precisar mesmo.")
    if _jr_vbs_off(kind, op, restore_to):
        needs, names = journal_ac_needs_vbs()
        if needs:
            return _jr_vbs_refusal(names)
    return None


# ---------------------------------------------------------------------------
# Backups before the first write: reg export / powercfg export (real Windows only), once per key per session
# ---------------------------------------------------------------------------

def _jr_backup(kind, op):
    if DRY_RUN or not IS_WIN:
        return None
    try:
        os.makedirs(JOURNAL_BACKUP_DIR, exist_ok=True)
        if kind in ("reg", "reg_pair", "reg_token"):
            full = "%s\\%s" % (op["hive"].upper(), op["path"])
            if full.lower() in _JR_EXPORTED:
                return None
            safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", full)[-80:]
            dest = os.path.join(JOURNAL_BACKUP_DIR, "%s_%s.reg" % (ts_compact(), safe))
            if reg_export(full, dest):
                _JR_EXPORTED.add(full.lower())
                return dest
        elif kind == "power_index" and op.get("scheme"):
            k = "pow:" + op["scheme"].lower()
            if k in _JR_EXPORTED:
                return None
            dest = os.path.join(JOURNAL_BACKUP_DIR, "%s_%s.pow" % (ts_compact(), op["scheme"]))
            rc, _o, _e = run([sys_exe("powercfg"), "/export", dest, op["scheme"]])
            if rc == 0:
                _JR_EXPORTED.add(k)
                return dest
    except Exception as e:
        log("journal backup skipped: %s" % e, level="warn")
    return None


# ---------------------------------------------------------------------------
# Apply one op through the journal (the only way VOLT changes the system)
# ---------------------------------------------------------------------------

def journal_apply_op(kind, op, after, source, label_l=None, group=None, item=None, reboot=False, temporary=False,
                     accept=None, kept=False):
    """Apply one change with write-ahead journaling. Returns a per-change result:
    {ok, status: applied|already|failed|refused, entry: id|None, message: L, before, after, current}"""
    _jr_load()
    op = dict(op)
    label_l = label_l or L(journal_target_text(kind, op))
    banned = _jr_banned(kind, op, after)
    if banned:
        return {"ok": False, "status": "refused", "entry": None, "message": banned}
    if _jr_vbs_off(kind, op, after):
        needs, names = journal_ac_needs_vbs()
        if needs:
            return {"ok": False, "status": "refused", "entry": None, "message": _jr_vbs_refusal(names)}
    if kind == "power_index" and op.get("ac") is False:
        return {"ok": False, "status": "refused", "entry": None,
                "message": L("VOLT only changes power settings used on AC (charger), never on battery.",
                             "O VOLT só muda ajustes de energia da tomada, nunca os da bateria.")}
    if not DRY_RUN and _jr_needs_admin(kind, op) and not _jr_is_admin():
        return {"ok": False, "status": "refused", "entry": None,
                "message": L("Needs Administrator. Restart VOLT as administrator.",
                             "Precisa de administrador. Abra o VOLT como administrador.")}
    if _jr_is_hkcu(kind, op) and journal_admin_protection():
        return {"ok": False, "status": "refused", "entry": None,
                "message": L("Blocked: Windows 'Administrator protection' is on, so this per-user setting would land in a "
                             "hidden admin profile instead of yours. Change it in Windows Settings.",
                             "Bloqueado: a 'Proteção de administrador' do Windows está ligada, então esta configuração do "
                             "seu usuário iria para um perfil oculto de administrador. Mude pelas Configurações do Windows.")}
    if kind == "power_overlay":
        try:
            src = power_source() or {}
        except Exception:
            src = {}
        if src.get("on_ac") is False:
            return {"ok": False, "status": "refused", "entry": None,
                    "message": L("Plug in the charger first: VOLT only changes the power mode used on AC.",
                                 "Ligue o carregador antes: o VOLT só muda o modo de energia usado na tomada.")}
    if kind == "power_index" and op.get("scheme") in (None, "", "active"):
        try:
            op["scheme"] = power_active_scheme() if (IS_WIN and not DEMO) else "381b4222-f694-41f0-9685-ff5bb260df2e"
        except Exception:
            op["scheme"] = None
        if not op["scheme"]:
            return {"ok": False, "status": "failed", "entry": None,
                    "message": L("Could not read the active power plan.", "Não consegui ler o plano de energia ativo.")}
        op["ac"] = True
    with _JR_LOCK:
        ok, before = _jr_read(kind, op, use_cache=False)
        if not ok:
            return {"ok": False, "status": "failed", "entry": None,
                    "message": L("Could not read the current value, so nothing was changed.",
                                 "Não consegui ler o valor atual, então nada foi alterado.")}
        targets = [after] + list(accept or [])
        if any(_jr_eq(kind, before, t) for t in targets):
            return {"ok": True, "status": "already", "entry": None, "before": before, "current": before,
                    "message": L("Already at the target value. Nothing to change.", "Já está no valor desejado. Nada a mudar.")}
        backup_file = _jr_backup(kind, op)
        seq, eid = _jr_new_id()
        entry = {"id": eid, "seq": seq, "when": now_iso(), "group": group, "kind": kind, "op": op,
                 "target": journal_target_text(kind, op), "label": label_l, "before": before, "after": after,
                 "status": "pending", "source": source, "item": item, "reboot": bool(reboot),
                 "temporary": bool(temporary), "kept": bool(kept), "error": None, "backup_file": backup_file,
                 "dry": DRY_RUN, "volt": APP_VERSION}
        _jr_append({"ev": "entry", "entry": entry})
        wok, err = _jr_write(kind, op, after, before)
        rok, cur = _jr_read(kind, op, use_cache=False)
        if rok and _jr_eq(kind, cur, after):
            msg = L("Applied and read back.", "Aplicado e conferido.")
            result = "verified"
            if kind == "hp_perf":
                # the HP thermal profile has no WMI read: only the GPU power part is really read back
                result = "verified_partial"
                msg = L("Applied. GPU power was read back from the BIOS; the HP thermal mode cannot be read back by "
                        "Windows, so VOLT only knows the BIOS accepted it.",
                        "Aplicado. A potência da GPU foi conferida na BIOS; o modo térmico da HP não pode ser lido "
                        "pelo Windows, então o VOLT só sabe que a BIOS aceitou.")
            _jr_status(eid, "applied", result=result, extra={"applied_when": now_iso()})
            return {"ok": True, "status": "applied", "entry": eid, "before": before, "after": after, "current": cur,
                    "reboot": bool(reboot), "message": msg}
        # failed. If the value provably never moved, close the entry. Otherwise try to put "before" back and read
        # again; when that cannot be proven either, the entry STAYS ACTIVE (in doubt) so Undo / RESTAURAR_TUDO can
        # still reach it (3-way: it is only touched while the live value still matches what VOLT wrote).
        why = err or ("value read back differs" if rok else "could not read back")
        if rok and _jr_eq(kind, cur, before):
            _jr_status(eid, "failed", result="not_applied", error=why)
            return {"ok": False, "status": "failed", "entry": eid, "before": before, "current": cur,
                    "message": L("Windows did not accept the change (%s). Nothing was changed." % why,
                                 "O Windows não aceitou a mudança (%s). Nada foi alterado." % why)}
        try:
            _jr_write(kind, op, before, cur if rok else None)
        except Exception:
            log_exc("journal rollback %s" % eid)
        rok2, cur2 = _jr_read(kind, op, use_cache=False)
        if rok2 and _jr_eq(kind, cur2, before):
            _jr_status(eid, "failed", result="rolled_back", error=why)
            return {"ok": False, "status": "failed", "entry": eid, "before": before, "current": cur2,
                    "message": L("Windows did not accept the change (%s). VOLT put the original value back and read it." % why,
                                 "O Windows não aceitou a mudança (%s). O VOLT recolocou o valor original e conferiu." % why)}
        _jr_status(eid, "applied", result="in_doubt", error=why, extra={"in_doubt": True, "applied_when": now_iso()})
        log("journal: %s left in doubt (%s); kept active for undo" % (eid, why), level="warn")
        return {"ok": False, "status": "failed", "entry": eid, "in_doubt": True, "before": before,
                "current": cur2 if rok2 else None,
                "message": L("Windows did not confirm the change (%s) and VOLT could not prove the original value is back. "
                             "The change stays in the journal, so Undo or RESTAURAR_TUDO can still put it back." % why,
                             "O Windows não confirmou a mudança (%s) e o VOLT não conseguiu provar que o valor original voltou. "
                             "A mudança fica no diário, então Desfazer ou o RESTAURAR_TUDO ainda conseguem desfazer." % why)}


# ---------------------------------------------------------------------------
# Revert (3-way)
# ---------------------------------------------------------------------------

def journal_revert_entry(entry_id, force=False):
    """Revert one applied entry. Returns {id, result: reverted|already|changed|failed|skipped, message: L}."""
    _jr_load()
    with _JR_LOCK:
        e = _JR["entries"].get(entry_id)
        if e is None:
            return {"id": entry_id, "result": "failed", "message": L("Unknown journal entry.", "Registro desconhecido no diário.")}
        e = copy.deepcopy(e)
        label = e.get("label") or L(e.get("target") or entry_id)
        base = {"id": entry_id, "item": e.get("item"), "label": label, "kind": e.get("kind")}
        if e.get("status") != "applied":
            base.update(result="skipped", message=L("Not active (status %s), nothing to undo." % e.get("status"),
                                                    "Não está ativo (estado %s), nada a desfazer." % e.get("status")))
            return base
        kind, op = e["kind"], e.get("op") or {}
        if kind == "custom":
            base.update(result="failed", message=L("This old change has no automatic undo: %s" % (e.get("manual") or ""),
                                                   "Esta mudança antiga não tem desfazer automático: %s" % (e.get("manual") or "")))
            _jr_status(entry_id, "applied", result="manual_only")
            return base
        if kind == "power_overlay":
            try:
                if (power_source() or {}).get("on_ac") is False:
                    base.update(result="failed", message=L("Plug in the charger to undo the power mode (it is stored per power source).",
                                                           "Ligue o carregador para desfazer o modo de energia (ele é guardado por fonte de energia)."))
                    return base
            except Exception:
                pass
        if _jr_is_hkcu(kind, op) and journal_admin_protection():
            base.update(result="failed", message=L("Blocked by Administrator protection (per-user setting). Change it in Windows Settings.",
                                                   "Bloqueado pela Proteção de administrador (configuração do usuário). Mude pelas Configurações do Windows."))
            return base
        if not DRY_RUN and _jr_needs_admin(kind, op) and not _jr_is_admin():
            base.update(result="failed", message=L("Needs Administrator.", "Precisa de administrador."))
            return base
        before, after = e.get("before"), e.get("after")
        restore_to = before
        # HVCI and similar: never delete a value whose absence means "off"; write the stock value instead (S9 #5)
        if kind == "reg" and not (before or {}).get("exists") and op.get("stock") is not None:
            restore_to = {"exists": True, "value": op["stock"], "type": op.get("rtype", 4)}
        block = _jr_revert_block(kind, op, restore_to)
        if block:
            _jr_status(entry_id, "applied", result="red_line", extra={"revert_error": "red_line"})
            base.update(result="failed", message=block)
            return base
        ok, cur = _jr_read(kind, op, use_cache=False)
        if not ok:
            _jr_status(entry_id, "applied", result="unreadable", extra={"revert_error": "unreadable"})
            base.update(result="failed", message=L("Could not read the current value; left as is.",
                                                   "Não consegui ler o valor atual; deixei como está."))
            return base
        if _jr_eq(kind, cur, restore_to) or _jr_eq(kind, cur, before):
            _jr_status(entry_id, "reverted", result="already", extra={"reverted_when": now_iso()})
            base.update(result="already", message=L("Already back at the original value.", "Já estava de volta ao valor original."))
            return base
        if not _jr_eq(kind, cur, after) and not force:
            _jr_status(entry_id, "applied", result="changed", extra={"changed_since": now_iso(), "current_seen": cur})
            base.update(result="changed", current=cur,
                        message=L("Changed since VOLT (now: %s). Skipped so your or Windows' newer setting is kept."
                                  % journal_fmt_value(kind, op, cur)["en"],
                                  "Mudou depois do VOLT (agora: %s). Pulei para não apagar uma configuração mais nova sua ou do Windows."
                                  % journal_fmt_value(kind, op, cur)["pt"]))
            return base
        wok, err = _jr_write(kind, op, restore_to, cur)
        rok, now = _jr_read(kind, op, use_cache=False)
        if rok and (_jr_eq(kind, now, restore_to) or _jr_eq(kind, now, before)):
            _jr_status(entry_id, "reverted", result="forced" if (force and not _jr_eq(kind, cur, after)) else "reverted",
                       extra={"reverted_when": now_iso()})
            base.update(result="reverted", message=L("Restored to the original value.", "Restaurado para o valor original."))
            return base
        why = err or "value read back differs"
        _jr_status(entry_id, "applied", result="revert_failed", extra={"revert_error": why})
        base.update(result="failed", message=L("Undo failed (%s). The entry is kept so you can try again." % why,
                                               "Não consegui desfazer (%s). O registro continua guardado para tentar de novo." % why))
        return base


def journal_revert_ids(ids, force=False, job=None):
    """Revert several entries in REVERSE order of application. Returns list of per-entry results."""
    _jr_load()
    with _JR_LOCK:
        known = [_JR["entries"][i] for i in ids if i in _JR["entries"]]
    unknown = [i for i in ids if i not in _JR["entries"]]
    known.sort(key=lambda e: safe_int(e.get("seq"), 0) or 0, reverse=True)
    out = []
    n = max(1, len(known))
    for k, e in enumerate(known):
        if job_cancelled(job):
            out.append({"id": e["id"], "result": "skipped", "message": L("Cancelled.", "Cancelado.")})
            continue
        job_progress(job, 5 + int(90 * k / n), L("Undoing: %s" % (e.get("label") or {}).get("en", e["id"]),
                                                 "Desfazendo: %s" % (e.get("label") or {}).get("pt", e["id"])))
        try:
            out.append(journal_revert_entry(e["id"], force=force))
        except Exception as ex:
            log_exc("revert %s" % e["id"])
            out.append({"id": e["id"], "result": "failed", "message": L("Error: %s" % ex, "Erro: %s" % ex)})
    for i in unknown:
        out.append({"id": i, "result": "failed", "message": L("Unknown journal entry.", "Registro desconhecido no diário.")})
    _jr_after_change()
    return out


def journal_undo(job, ids, force=False):
    """Job function: undo the given journal entry ids (kept legacy entries included when named explicitly)."""
    if not isinstance(ids, (list, tuple)):
        raise ApiError(400, L("ids must be a list", "ids precisa ser uma lista"))
    res = journal_revert_ids(list(ids), force=force, job=job)
    return {"results": res, "summary": _jr_summary(res), "rescue_cmd": JOURNAL_RESCUE_CMD if os.path.exists(JOURNAL_RESCUE_CMD) else None}


def journal_restore_all(job, include_kept=False, force=False):
    """Job function: revert every change VOLT made (newest first). Kept legacy entries are listed, not undone,
    unless include_kept=True. Works without the UI (--restore-all)."""
    _jr_load()
    ents = [e for e in journal_entries() if e.get("status") == "applied"]
    kept = [e for e in ents if e.get("kept")]
    todo = [e["id"] for e in ents if include_kept or not e.get("kept")]
    job_progress(job, 2, L("Reverting %d change(s)" % len(todo), "Revertendo %d mudança(s)" % len(todo)))
    res = journal_revert_ids(todo, force=force, job=job)
    out = {"results": res, "summary": _jr_summary(res), "kept_skipped": 0, "kept_note": None}
    if kept and not include_kept:
        out["kept_skipped"] = len(kept)
        out["kept_note"] = L("%d older change(s) imported from VOLT 2 were kept on purpose (for example games pinned to the RTX). "
                             "Undo them one by one in the journal if you want." % len(kept),
                             "%d mudança(s) antigas importadas do VOLT 2 foram mantidas de propósito (por exemplo jogos fixados na RTX). "
                             "Desfaça uma a uma no diário se quiser." % len(kept))
    job_progress(job, 100, out["summary"])
    return out


def _jr_summary(results):
    c = collections.Counter(r.get("result") for r in results)
    return L("%d restored, %d already original, %d changed since VOLT (skipped), %d failed"
             % (c.get("reverted", 0), c.get("already", 0), c.get("changed", 0), c.get("failed", 0)),
             "%d restaurada(s), %d já no original, %d mudaram depois do VOLT (puladas), %d falharam"
             % (c.get("reverted", 0), c.get("already", 0), c.get("changed", 0), c.get("failed", 0)))


def journal_cleanup_temporary():
    """Revert temporary changes (timer pin, temporary GPU preference). Called by the server on idle shutdown."""
    ids = [e["id"] for e in journal_entries() if e.get("status") == "applied" and e.get("temporary")]
    if not ids:
        return []
    return journal_revert_ids(ids, force=True)


def journal_recover():
    """Startup reconciliation of entries left 'pending' by a crash: compare the live value with before/after."""
    _jr_load()  # loading runs the recovery itself the first time
    with _JR_LOCK:
        if _JR["recovered"]:
            return []
        _JR["recovered"] = True
        pend = [copy.deepcopy(e) for e in _JR["entries"].values() if e.get("status") == "pending"]
    out = []
    for e in pend:
        ok, cur = _jr_read(e["kind"], e.get("op") or {}, use_cache=False)
        if ok and _jr_eq(e["kind"], cur, e.get("after")):
            _jr_status(e["id"], "applied", result="recovered")
            out.append((e["id"], "applied"))
        elif ok and _jr_eq(e["kind"], cur, e.get("before")):
            _jr_status(e["id"], "failed", result="interrupted", error="interrupted before the change")
            out.append((e["id"], "failed"))
        else:
            _jr_status(e["id"], "applied", result="in_doubt", extra={"changed_since": now_iso()})
            out.append((e["id"], "in_doubt"))
    # temporary changes from a dead session (helper gone) are closed
    for e in journal_entries():
        if e.get("status") == "applied" and e.get("temporary"):
            ok, cur = _jr_read(e["kind"], e.get("op") or {}, use_cache=False)
            if ok and _jr_eq(e["kind"], cur, e.get("before")):
                _jr_status(e["id"], "reverted", result="session_ended", extra={"reverted_when": now_iso()})
    if out:
        log("journal recovery: %s" % out, level="warn")
    return out


# ---------------------------------------------------------------------------
# Queries for the UI / other modules
# ---------------------------------------------------------------------------

def journal_item_entries(item_id, statuses=("applied",)):
    return [e for e in journal_entries() if e.get("item") == item_id and e.get("status") in statuses]


def journal_boot_time():
    try:
        if HAVE_PSUTIL:
            return datetime.fromtimestamp(psutil.boot_time())
    except Exception:
        pass
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            return datetime.now() - timedelta(seconds=float(f.read().split()[0]))
    except Exception:
        return None


def journal_entry_pending_reboot(e):
    if not e.get("reboot") or e.get("status") != "applied":
        return False
    bt = journal_boot_time()
    try:
        when = datetime.strptime(str(e.get("applied_when") or e.get("when"))[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return bt is None or when > bt


def journal_counts():
    _jr_load()
    ents = journal_entries()
    act = [e for e in ents if e.get("status") == "applied"]
    return {"applied": len([e for e in act if not e.get("kept")]), "kept": len([e for e in act if e.get("kept")]),
            "temporary": len([e for e in act if e.get("temporary")]),
            "changed": len([e for e in act if e.get("changed_since")]),
            "failed": len([e for e in ents if e.get("status") == "failed"]),
            "reverted": len([e for e in ents if e.get("status") == "reverted"]),
            "pending_reboot": len([e for e in act if journal_entry_pending_reboot(e)]),
            "torn_lines": _JR["torn"], "unreadable_lines": _JR["bad_mid"]}


def journal_reboot_pending():
    return journal_counts()["pending_reboot"] > 0


def _jr_entry_view(e):
    kind, op = e.get("kind"), e.get("op") or {}
    v = {k: e.get(k) for k in ("id", "seq", "when", "group", "kind", "target", "label", "status", "source", "item",
                               "reboot", "temporary", "kept", "error", "changed_since", "revert_error",
                               "reverted_when", "applied_when", "backup_file", "dry", "manual")}
    v["before"] = e.get("before")
    v["after"] = e.get("after")
    try:
        v["before_text"] = journal_fmt_value(kind, op, e.get("before")) if kind != "custom" else L(str(e.get("before")))
        v["after_text"] = journal_fmt_value(kind, op, e.get("after")) if kind != "custom" else L(str(e.get("after")))
    except Exception:
        v["before_text"] = v["after_text"] = L("?")
    v["group_title"] = (_JR["groups"].get(e.get("group")) or {}).get("label")
    v["pending_reboot"] = journal_entry_pending_reboot(e)
    v["can_undo"] = e.get("status") == "applied" and kind != "custom"
    return v


def journal_list(include_inactive=True, limit=2000):
    """API view: entries newest first, groups, counts."""
    _jr_load()
    ents = journal_entries()
    if not include_inactive:
        ents = [e for e in ents if e.get("status") == "applied"]
    ents.sort(key=lambda e: safe_int(e.get("seq"), 0) or 0, reverse=True)
    return {"entries": [_jr_entry_view(e) for e in ents[:limit]],
            "groups": list(_JR["groups"].values())[-200:],
            "counts": journal_counts(),
            "legacy": _JR["legacy"],
            "rescue_cmd": JOURNAL_RESCUE_CMD if os.path.exists(JOURNAL_RESCUE_CMD) else None,
            "file": JOURNAL_FILE, "dry": DRY_RUN, "demo": DEMO}


def journal_export():
    """Plain list for the report bundle (anonymized by the caller)."""
    return {"entries": [_jr_entry_view(e) for e in journal_entries()], "counts": journal_counts(), "legacy": _JR["legacy"]}


# ---------------------------------------------------------------------------
# After every change: invalidate caches, regenerate the rescue script, tell the UI
# ---------------------------------------------------------------------------

def _jr_after_change():
    _JR_CACHE.clear()
    try:
        journal_write_rescue_cmd()
    except Exception:
        log_exc("rescue cmd")
    try:
        cat_invalidate()
    except Exception:
        pass
    emit("journal", journal_counts())


def _jr_cmd_ok(s):
    s = str(s)
    return all(32 <= ord(ch) < 127 for ch in s) and not any(ch in s for ch in '"%^&|<>!')


def _jr_ascii(s):
    return re.sub(r"[^A-Za-z0-9 _.,:;()\[\]{}=+@#/\\-]", "?", str(s))[:160]


def _jr_reg_type_name(t):
    return {1: "REG_SZ", 2: "REG_EXPAND_SZ", 3: "REG_BINARY", 4: "REG_DWORD", 7: "REG_MULTI_SZ", 11: "REG_QWORD"}.get(t, "REG_SZ")


# System tools by absolute path: the rescue script runs elevated, and cmd.exe looks in the current folder (volt_data,
# user-writable) before PATH.
_JR_REG_EXE = '"%SystemRoot%\\System32\\reg.exe"'
_JR_SC_EXE = '"%SystemRoot%\\System32\\sc.exe"'
_JR_POWERCFG_EXE = '"%SystemRoot%\\System32\\powercfg.exe"'


def _jr_cmd_q(s):
    """One quoted argument for reg.exe / sc.exe. They split their command line with the C runtime rules, where a
    backslash right before the closing quote escapes it ("C:\\dir\\" eats the rest of the line), so trailing
    backslashes are doubled. Callers already refused quotes, percent signs and other cmd.exe metacharacters."""
    s = str(s)
    m = re.search(r"\\+$", s)
    if m:
        s += m.group(0)
    return '"%s"' % s


def _jr_reg_cmd(full_key, name, val):
    """reg.exe line that puts one value back (val dict), or None when it cannot be written safely in cmd."""
    vflag = "/ve" if name == "" else "/v %s" % _jr_cmd_q(name)
    if not (val or {}).get("exists"):
        return "%s delete %s %s /f >nul 2>&1" % (_JR_REG_EXE, _jr_cmd_q(full_key), vflag)
    if val.get("b64") is not None:
        if val.get("type") not in (None, 3):
            return None  # bytes of REG_NONE / other raw types: reg.exe could only write them as REG_BINARY
        data = base64.b64decode(val["b64"]).hex()
        return '%s add %s %s /t REG_BINARY /d "%s" /f >nul' % (_JR_REG_EXE, _jr_cmd_q(full_key), vflag, data)
    t = val.get("type")
    if t is None:
        t = 4  # REG_NONE (0) stays 0 and goes MANUAL below, it is never turned into REG_DWORD
    if t not in (1, 2, 4, 7, 11):
        return None
    data = val.get("value")
    if t == 7:
        parts = data if isinstance(data, list) else [data]
        if any((not _jr_cmd_ok(x)) or "\\0" in str(x) for x in parts):
            return None
        data = "\\0".join(str(x) for x in parts)
    elif t in (4, 11):
        n = safe_int(data, None)
        if n is None or n < 0:
            return None
        data = str(n)
    data = "" if data is None else str(data)
    if not _jr_cmd_ok(data) or data.startswith(("/", "-")):
        return None
    return "%s add %s %s /t %s /d %s /f >nul" % (_JR_REG_EXE, _jr_cmd_q(full_key), vflag, _jr_reg_type_name(t),
                                                  _jr_cmd_q(data))


def _jr_rescue_lines(e, strings=None):
    """cmd lines that revert one entry. `strings` carries the REG_SZ values shared by several pair / token entries
    (DirectXUserGlobalSettings holds SwapEffectUpgradeEnable AND VRROptimizeEnable): each line writes the string as
    the script has left it so far, so a later line never re-adds a pair an earlier line removed."""
    strings = {} if strings is None else strings
    kind, op, before = e.get("kind"), e.get("op") or {}, e.get("before")
    label = _jr_ascii((e.get("label") or {}).get("en", e.get("target")))
    lines = ["echo %s" % label.replace("(", "[").replace(")", "]")]
    manual = None
    if kind in ("reg", "reg_pair", "reg_token"):
        full_key = "%s\\%s" % (op.get("hive"), op.get("path"))
        name = op.get("name")
        val = before
        reg_manual = "registry value %s in %s" % (_jr_ascii(name), _jr_ascii(full_key))
        if kind in ("reg_pair", "reg_token"):
            sk = ("%s\\%s\\%s" % (op.get("hive"), op.get("path"), name)).lower()
            curs = strings.get(sk)
            if curs is None:
                ok, cur = _jr_read_reg_full(op["hive"], op["path"], op["name"])
                if ok and cur is not None and (not cur.get("exists") or isinstance(cur.get("value"), str)):
                    curs = cur.get("value") if cur.get("exists") else ""
            if curs is None:
                val = None
                manual = reg_manual  # unreadable now: writing a guess would drop the other pairs in that string
            else:
                new = _jr_pair_set(curs, op["pair"], before) if kind == "reg_pair" else _jr_tokens_set(curs, op["token"], bool(before))
                strings[sk] = new
                val = {"exists": True, "value": new, "type": 1} if new else {"exists": False}
        elif not (before or {}).get("exists") and op.get("stock") is not None:
            val = {"exists": True, "value": op["stock"], "type": op.get("rtype", 4)}
        if manual:
            pass
        elif _jr_vbs_off(kind, op, val):
            manual = "Memory integrity: Windows Security, Device security, Core isolation"
        elif _jr_banned(kind, op, val):
            manual = "%s (VOLT never writes this value back)" % reg_manual
        elif not (_jr_cmd_ok(full_key) and _jr_cmd_ok(name)):
            manual = reg_manual
        else:
            line = _jr_reg_cmd(full_key, str(name), val)
            if line:
                lines.append(line)
            else:
                manual = reg_manual
    elif kind == "service":
        b = before or {}
        if b.get("exists") is False or not _jr_cmd_ok(op.get("name")):
            manual = "service %s" % _jr_ascii(op.get("name"))
        else:
            st = {"automatic": "delayed-auto" if b.get("delayed") else "auto", "manual": "demand",
                  "disabled": "disabled"}.get(b.get("start"))
            if st:
                lines.append("%s config %s start= %s >nul" % (_JR_SC_EXE, _jr_cmd_q(op["name"]), st))
                if b.get("running"):
                    lines.append("%s start %s >nul 2>&1" % (_JR_SC_EXE, _jr_cmd_q(op["name"])))
            else:
                manual = "service %s" % op["name"]
    elif kind == "power_index":
        ids = [str(op.get(k) or "") for k in ("scheme", "sub", "setting")]
        if before is None or not all(_JR_GUID_RX.match(x) for x in ids) or op.get("ac") is False:
            manual = "power setting %s" % _jr_ascii(op.get("alias_setting") or op.get("setting"))
        else:
            lines.append("%s /setacvalueindex %s %s %s %d" % (_JR_POWERCFG_EXE, ids[0], ids[1], ids[2], safe_int(before, 0)))
            lines.append("%s /setactive scheme_current" % _JR_POWERCFG_EXE)
    elif kind == "hiberfile":
        b = before or {}
        if b.get("enabled"):
            lines.append("%s /hibernate on" % _JR_POWERCFG_EXE)
            lines.append("%s /hibernate /type %s" % (_JR_POWERCFG_EXE, "reduced" if b.get("type") == "reduced" else "full"))
        else:
            lines.append("%s /hibernate off" % _JR_POWERCFG_EXE)
    elif kind == "power_overlay":
        manual = "Settings > System > Power > Power mode"
    elif kind == "startup":
        manual = "Task Manager > Startup apps > %s" % _jr_ascii(op.get("name") or op.get("id"))
    elif kind == "timer_pin":
        manual = "ends by itself when VOLT closes or Windows restarts"
    elif kind == "mouse_epp":
        if before:
            for vn, vd in (("MouseSpeed", "1"), ("MouseThreshold1", "6"), ("MouseThreshold2", "10")):
                lines.append('%s add "HKCU\\Control Panel\\Mouse" /v %s /t REG_SZ /d "%s" /f >nul' % (_JR_REG_EXE, vn, vd))
        else:
            manual = "Mouse settings > Enhance pointer precision"
    else:
        manual = {"nic_prop": "Device Manager > network adapter > Advanced > %s" % _jr_ascii(op.get("keyword")),
                  "hp_perf": "run RESTAURAR_TUDO.bat (HP firmware setting)",
                  "hp_fanmax": "run RESTAURAR_TUDO.bat (HP fan setting)",
                  "display_hz": "Settings > Display > Advanced display > refresh rate",
                  "trim": "fsutil behavior set DisableDeleteNotify 0",
                  "bcd": "boot option (VOLT only removes old leftovers; nothing to put back)"}.get(kind, "see VOLT journal")
    if manual:
        lines.append("echo   MANUAL: %s" % _jr_ascii(str(manual).replace(" > ", ", ")).replace("(", "[").replace(")", "]"))
    return lines


def journal_write_rescue_cmd():
    """DATA_DIR/VOLT_RESTAURAR.cmd: reverts the applied (non-kept) entries with reg.exe / sc.exe / powercfg only,
    newest first. ASCII + CRLF, self-elevating, atomic replace. Works without Python."""
    ents = [e for e in journal_entries() if e.get("status") == "applied" and not e.get("kept")]
    ents.sort(key=lambda e: safe_int(e.get("seq"), 0) or 0, reverse=True)
    kept = len([e for e in journal_entries() if e.get("status") == "applied" and e.get("kept")])
    out = ["@echo off",
           "REM VOLT %s rescue script, generated %s. Reverts what VOLT changed, newest first." % (APP_VERSION, now_iso()),
           "REM Uses only reg.exe, sc.exe and powercfg (by full path). Safe to run more than once.",
           '"%SystemRoot%\\System32\\net.exe" session >nul 2>&1',
           "if errorlevel 1 (",
           # the script path goes through an environment variable: an apostrophe in it (O'Brien, "Andre's PC")
           # would end a '...' PowerShell literal; a variable value is never re-parsed
           '  set "VOLT_RESCUE_CMD=%~f0"',
           "  \"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe\" -NoProfile -Command \"Start-Process -FilePath $env:VOLT_RESCUE_CMD -Verb RunAs\"",
           "  exit /b",
           ")",
           "echo VOLT: desfazendo %d mudanca(s) / undoing %d change(s)" % (len(ents), len(ents))]
    strings = {}
    for e in ents:
        out.extend(_jr_rescue_lines(e, strings))
    if kept:
        out.append("echo %d mudanca(s) antigas do VOLT 2 mantidas de proposito (jogos na RTX). Use o VOLT para desfazer." % kept)
    out.append("echo Pronto. Reinicie o Windows se algum item pedia reinicio. / Done. Restart Windows if an item needed it.")
    out.append("pause")
    text = "\r\n".join(_jr_ascii_line(l) for l in out) + "\r\n"
    tmp = JOURNAL_RESCUE_CMD + ".tmp"
    with open(tmp, "wb") as f:
        f.write(text.encode("ascii", "replace"))
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    os.replace(tmp, JOURNAL_RESCUE_CMD)
    return JOURNAL_RESCUE_CMD


def _jr_ascii_line(s):
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in s)


# ---------------------------------------------------------------------------
# Restore point
# ---------------------------------------------------------------------------

_JR_RP_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$res = [ordered]@{ok=$false; seq=$null; before=$null; protection=$null; err=$null}
$k = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore'
$vol = (Get-CimInstance Win32_Volume -Filter "DriveLetter='C:'").DeviceID
$spp = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\SPP\Clients').'{09F7EDC5-294E-4180-AF6A-FB0E6A0E9513}'
if ($vol -and ($vol -match '\{[0-9A-Fa-f-]+\}')) {
  $g = $matches[0]
  if ($spp) { $res.protection = [bool](@($spp) | Where-Object { $_ -like ('*' + $g + '*') }) } else { $res.protection = $false }
}
if ($res.protection -eq $false) { $res.err = 'protection_off'; $res | ConvertTo-Json -Compress; return }
$old = (Get-ItemProperty -Path $k -Name SystemRestorePointCreationFrequency).SystemRestorePointCreationFrequency
$res.before = (Get-ComputerRestorePoint | Measure-Object SequenceNumber -Maximum).Maximum
try {
  New-ItemProperty -Path $k -Name SystemRestorePointCreationFrequency -PropertyType DWord -Value 0 -Force | Out-Null
  Checkpoint-Computer -Description $env:VOLT_ARG_DESC -RestorePointType MODIFY_SETTINGS -ErrorAction Stop -WarningAction SilentlyContinue
} catch { $res.err = $_.Exception.Message }
finally {
  if ($null -eq $old) { Remove-ItemProperty -Path $k -Name SystemRestorePointCreationFrequency }
  else { Set-ItemProperty -Path $k -Name SystemRestorePointCreationFrequency -Value $old }
}
$after = (Get-ComputerRestorePoint | Measure-Object SequenceNumber -Maximum).Maximum
if ($after -and (($null -eq $res.before) -or ($after -gt $res.before))) { $res.ok = $true; $res.seq = $after }
$res | ConvertTo-Json -Compress
"""


def restore_point_create(desc="VOLT", job=None):
    """Create a System Restore point and VERIFY a new sequence number. Returns {ok, seq, reason: L}."""
    desc = re.sub(r"[^A-Za-z0-9 _.,:()-]", "", str(desc or "VOLT"))[:60] or "VOLT"
    job_progress(job, 5, L("Creating a restore point (can take a minute)", "Criando um ponto de restauração (pode levar um minuto)"))
    if DRY_RUN:
        sim = _jr_sim()
        seq = int(sim.get("rp_seq", 41)) + 1
        _jr_sim_set("rp_seq", seq)
        return {"ok": True, "seq": seq, "simulated": True,
                "reason": L("Simulated restore point (demo / dry run: nothing was created).",
                            "Ponto de restauração simulado (demo / teste: nada foi criado).")}
    try:
        res = ps_json(_JR_RP_SCRIPT, timeout=420, env={"VOLT_ARG_DESC": desc}) or {}
    except Exception as e:
        res = {"ok": False, "err": str(e)}
    if res.get("ok"):
        log("restore point created seq=%s" % res.get("seq"))
        return {"ok": True, "seq": res.get("seq"), "reason": L("Restore point %s created and verified." % res.get("seq"),
                                                                 "Ponto de restauração %s criado e conferido." % res.get("seq"))}
    err = str(res.get("err") or "no new restore point appeared")
    if err == "protection_off":
        reason = L("System Protection is off on C:, so Windows cannot create restore points. VOLT relies on its own journal "
                   "(every change can still be undone). To turn it on: Create a restore point > Configure > Turn on.",
                   "A Proteção do Sistema está desligada no C:, então o Windows não cria pontos de restauração. O VOLT usa o "
                   "próprio diário (tudo continua podendo ser desfeito). Para ligar: Criar um ponto de restauração > Configurar > Ativar.")
    else:
        reason = L("Windows did not create a restore point (%s). VOLT relies on its own journal; every change can still be undone." % err[:160],
                   "O Windows não criou o ponto de restauração (%s). O VOLT usa o próprio diário; tudo continua podendo ser desfeito." % err[:160])
    log("restore point failed: %s" % err, level="warn")
    return {"ok": False, "seq": None, "reason": reason}


# ---------------------------------------------------------------------------
# VOLT 2 backup.json import (once): entries become KEPT changes, undoable one by one
# ---------------------------------------------------------------------------

def legacy_v2_import(path=None):
    """Import DATA_DIR/backup.json (VOLT 2 format) once. Returns {imported, skipped, file} or None if nothing to do."""
    _jr_load()  # the first load runs this import itself; later calls just report it
    with _JR_LOCK:
        if _JR["legacy"]:
            return {"imported": 0, "already": True, "count": _JR["legacy"].get("count", 0)}
        path = path or os.path.join(DATA_DIR, "backup.json")
        if not os.path.exists(path):
            return None
        data = read_json(path, None)
        if not isinstance(data, dict):
            log("legacy import: %s is not a readable VOLT 2 backup; left untouched" % path, level="warn")
            return None
        try:
            shutil.copy2(path, os.path.join(PATHS["journal"], "backup.v2.json"))
        except Exception:
            pass
        gid = "legacy-v2"
        # a crash in the middle of an earlier import left some entries but no legacy_import marker: resume, never
        # import the same VOLT 2 key twice (two active entries on one value would fight on undo)
        done_keys = set(str(e.get("legacy_key")) for e in _JR["entries"].values()
                        if e.get("group") == gid and e.get("legacy_key") is not None)
        if gid not in _JR["groups"]:
            _jr_append({"ev": "group", "group": gid, "when": now_iso(), "source": "legacy_v2",
                        "label": L("Changes made by VOLT 2 (kept)", "Mudanças feitas pelo VOLT 2 (mantidas)")})
        n = len(done_keys)
        for key, b in data.items():
            if not isinstance(b, dict) or str(key) in done_keys:
                continue
            try:
                ent = _jr_legacy_entry(key, b)
            except Exception:
                log_exc("legacy entry %s" % key)
                ent = None
            if not ent:
                continue
            seq, eid = _jr_new_id()
            ent.update({"id": eid, "seq": seq, "when": now_iso(), "group": gid, "status": "applied", "source": "legacy_v2",
                        "kept": True, "temporary": False, "error": None, "dry": DRY_RUN, "volt": "2.x",
                        "applied_when": "2026-09-30T18:45:00", "legacy_key": str(key)})
            _jr_append({"ev": "entry", "entry": ent})
            n += 1
            if DRY_RUN and ent["kind"] in ("reg_pair",):
                # the simulation mirrors his PC: those values really exist there
                op = ent["op"]
                k = ("reg:%s\\%s\\%s" % (op["hive"], op["path"], op["name"])).lower()
                if k not in _jr_sim():
                    _jr_sim_set(k, {"exists": True, "value": _jr_pair_set("", op["pair"], ent["after"]), "type": 1})
        _jr_append({"ev": "legacy_import", "file": anonymize_path(path), "count": n, "when": now_iso()})
        log("legacy v2 import: %d entries kept" % n)
    try:
        _jr_after_change()
    except Exception:
        pass
    return {"imported": n, "file": path}


def _jr_legacy_entry(key, b):
    kind = b.get("fix") or ""
    target = b.get("target")
    kw = b.get("kw") or {}
    orig = b.get("orig") or {}
    if kind == "gpu" and target:
        before = None
        if orig.get("exists") and isinstance(orig.get("value"), str):
            before = _jr_pair_get(orig.get("value"), "GpuPreference")
        name = kw.get("name") or os.path.basename(str(target))
        return {"kind": "reg_pair", "item": "game_gpu_pref:" + fix_hash(target),
                "op": {"hive": "HKCU", "path": JR_GPU_PREF_PATH, "name": target, "pair": "GpuPreference"},
                "target": "HKCU\\%s\\%s [GpuPreference]" % (JR_GPU_PREF_PATH, target), "before": before,
                "after": str(kw.get("pref", 2)), "reboot": False,
                "label": L("%s runs on the dedicated GPU (from VOLT 2)" % name, "%s roda na GPU dedicada (do VOLT 2)" % name)}
    if kind == "svc" and target:
        start = JR_SERVICE_START_ALIASES.get(str(orig.get("start") or "").lower(), orig.get("start"))
        want = JR_SERVICE_START_ALIASES.get(str(kw.get("start") or "disabled").lower(), "disabled")
        return {"kind": "service", "item": "svc:" + str(target).lower(), "op": {"name": target},
                "target": "service %s" % target, "before": {"exists": True, "start": start, "running": bool(orig.get("running"))},
                "after": {"start": want}, "reboot": False,
                "label": L("Service %s set to %s (from VOLT 2)" % (target, want), "Serviço %s em %s (do VOLT 2)" % (target, want))}
    if kind == "startup" and target:
        ent = kw.get("entry") or {}
        return {"kind": "startup", "item": "startup:" + fix_hash(target), "op": {"id": target, "name": ent.get("name")},
                "target": "startup %s" % (ent.get("name") or target), "before": {"enabled": True, "raw": orig.get("raw")},
                "after": {"enabled": False}, "reboot": False,
                "label": L("%s off at logon (from VOLT 2)" % (ent.get("name") or target),
                           "%s não abre com o Windows (do VOLT 2)" % (ent.get("name") or target))}
    if kind == "refresh" and target:
        return {"kind": "display_hz", "item": None, "op": {"device": target}, "target": "display %s" % target,
                "before": safe_int(orig.get("hz")), "after": safe_int(kw.get("hz")), "reboot": False,
                "label": L("Refresh rate of %s (from VOLT 2)" % target, "Taxa de atualização de %s (do VOLT 2)" % target)}
    if kind == "trim":
        return {"kind": "trim", "item": None, "op": {}, "target": "TRIM", "before": orig.get("enabled"), "after": True,
                "reboot": False, "label": L("TRIM on (from VOLT 2)", "TRIM ligado (do VOLT 2)")}
    # v2 tweak ids or unknown kinds: never discarded, manual instructions only
    return {"kind": "custom", "item": None, "op": {}, "target": str(key), "before": orig, "after": None, "reboot": False,
            "manual": L("VOLT 2 setting '%s'. Check it by hand or ask Claude with the report." % key,
                        "Ajuste '%s' do VOLT 2. Confira manualmente ou pergunte ao Claude com o relatório." % key),
            "label": L("VOLT 2 setting %s (no automatic undo)" % key, "Ajuste %s do VOLT 2 (sem desfazer automático)" % key)}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _jr_ids_from(body, field="ids", required=True):
    ids = (body or {}).get(field)
    if ids is None and not required:
        return None
    if not isinstance(ids, list) or len(ids) > 2000 or not all(isinstance(i, str) and 0 < len(i) <= 300 for i in ids):
        raise ApiError(400, L("Expected a list of ids.", "Esperava uma lista de ids."))
    return ids


@route("GET", "/api/journal")
def api_journal_list(req):
    q = getattr(req, "query", {}) or {}
    return journal_list(include_inactive=str(q.get("all", "1")) != "0")


@route("POST", "/api/journal/undo")
def api_journal_undo(req):
    body = getattr(req, "body", {}) or {}
    ids = _jr_ids_from(body)
    return job_submit("journal_undo", L("Undo changes", "Desfazer mudanças"), journal_undo, ids,
                      force=bool(body.get("force")), exclusive=True)


@route("POST", "/api/restore_all")
def api_restore_all(req):
    body = getattr(req, "body", {}) or {}
    return job_submit("restore_all", L("Restore everything VOLT changed", "Restaurar tudo que o VOLT mudou"),
                      journal_restore_all, include_kept=bool(body.get("include_kept")), force=bool(body.get("force")),
                      exclusive=True)


@route("POST", "/api/restore_point")
def api_restore_point(req):
    body = getattr(req, "body", {}) or {}
    desc = str(body.get("desc") or "VOLT %s" % APP_VERSION)
    return job_submit("restore_point", L("Create a restore point", "Criar ponto de restauração"),
                      lambda job: restore_point_create(desc, job), exclusive=True)


