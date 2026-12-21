# ===========================================================================
# MODULE 35_fixes.py
# ===========================================================================
# -*- coding: utf-8 -*-
# MODULE 35_fixes.py  [B2]
# Dynamic catalog items generated from what the scan sees (per game GPU preference and fullscreen flag, per startup
# entry, per service from the hog list, leftovers from old tweak guides), plus the special ops the journal calls:
# timer resolution helper, HP WMI BIOS (Performance mode, max fans), hibernation file, NIC advanced properties,
# HAGS capability read. Every write still goes through journal_apply_op (25).

FIX_TIMER_STATE = os.path.join(DATA_DIR, "timer_helper.json")
FIX_TIMER_STOP = os.path.join(DATA_DIR, "timer_helper.stop")
FIX_TIMER_TARGET_100NS = 5000  # 0.5 ms, clamped to the hardware finest value

# His 17 Steam games (v2 scan 2026-09-30), used as demo data and when no probe is available on Linux.
FIX_DEMO_GAMES = [
    ("Assetto Corsa", "c:\\program files (x86)\\steam\\steamapps\\common\\assettocorsa\\acs.exe", "244210"),
    ("BOMBANANA! Demo", "c:\\program files (x86)\\steam\\steamapps\\common\\BOMBANANA! Demo\\BOMBANANA.exe", "4747510"),
    ("Call of Duty: Black Ops II", "c:\\program files (x86)\\steam\\steamapps\\common\\Call of Duty Black Ops II\\t6mp.exe", "202970"),
    ("Chained Together", "c:\\program files (x86)\\steam\\steamapps\\common\\ChainedTogether\\ChainedTogether\\Binaries\\Win64\\ChainedTogether-Win64-Shipping.exe", "2567870"),
    ("Children of Morta", "c:\\program files (x86)\\steam\\steamapps\\common\\ChildrenOfMorta\\ChildrenOfMorta.exe", "330020"),
    ("Counter-Strike 2", "c:\\program files (x86)\\steam\\steamapps\\common\\Counter-Strike Global Offensive\\game\\bin\\win64\\cs2.exe", "730"),
    ("Dale & Dawson Stationery Supplies", "c:\\program files (x86)\\steam\\steamapps\\common\\Dale&Dawson\\DDSS.exe", "2920570"),
    ("Deadlock", "c:\\program files (x86)\\steam\\steamapps\\common\\Deadlock\\game\\bin\\win64\\deadlock.exe", "1422450"),
    ("Detroit: Become Human", "c:\\program files (x86)\\steam\\steamapps\\common\\Detroit Become Human\\DetroitBecomeHuman.exe", "1222140"),
    ("Lethal Company", "c:\\program files (x86)\\steam\\steamapps\\common\\Lethal Company\\Lethal Company.exe", "1966720"),
    ("Liar's Bar", "c:\\program files (x86)\\steam\\steamapps\\common\\Liar's Bar\\Liar's Bar.exe", "3097560"),
    ("MIMESIS", "c:\\program files (x86)\\steam\\steamapps\\common\\MIMESIS\\MIMESIS.exe", "2827200"),
    ("PICO PARK", "c:\\program files (x86)\\steam\\steamapps\\common\\PICO_PARK_ONLINE\\pico_park.exe", "1509960"),
    ("Pummel Party", "c:\\program files (x86)\\steam\\steamapps\\common\\Pummel Party\\PummelParty.exe", "880940"),
    ("Rocket League", "c:\\program files (x86)\\steam\\steamapps\\common\\rocketleague\\Binaries\\Win64\\RocketLeague.exe", "252950"),
    ("Sid Meier's Civilization VI", "c:\\program files (x86)\\steam\\steamapps\\common\\Sid Meier's Civilization VI\\Base\\Binaries\\Win64Steam\\CivilizationVI_DX12.exe", "289070"),
    ("Split Fiction", "c:\\program files (x86)\\steam\\steamapps\\common\\Split Fiction\\Split\\Binaries\\Win64\\SplitFiction.exe", "2001120"),
]

# His startup list (v2 scan): (id, name, enabled, command hint)
FIX_DEMO_STARTUP = [
    ("run:HKCU:64:HPSEU_Host_Launcher", "HPSEU_Host_Launcher", True, "HP System Event Utility"),
    ("run:HKCU:64:OneDrive", "OneDrive", True, "OneDrive.exe /background"),
    ("run:HKCU:64:Discord", "Discord", False, "Discord Update.exe"),
    ("run:HKCU:64:LGHUB", "LGHUB", True, "lghub.exe --background"),
    ("run:HKCU:64:Steam", "Steam", False, "steam.exe -silent"),
    ("run:HKCU:64:EpicGamesLauncher", "EpicGamesLauncher", False, "EpicGamesLauncher.exe -silent"),
    ("run:HKCU:64:Microsoft.Lists", "Microsoft.Lists", True, "OneDrive.Sync.Service.exe"),
    ("run:HKCU:64:Sophos Connect", "Sophos Connect", True, "scgui.exe"),
    ("run:HKCU:64:org.openvpn.client", "org.openvpn.client", True, "OpenVPNConnect.exe"),
    ("run:HKCU:64:electron.app.CurseForge", "electron.app.CurseForge", False, "CurseForge.exe"),
    ("run:HKCU:64:Windscribe", "Windscribe", True, "Windscribe.exe"),
    ("run:HKLM:64:SecurityHealth", "SecurityHealth", True, "SecurityHealthSystray.exe"),
    ("run:HKLM:64:RtkAudUService", "RtkAudUService", True, "RtkAudUService64.exe"),
    ("run:HKLM:32:openvpn-gui", "openvpn-gui", True, "openvpn-gui.exe"),
    ("run:HKLM:32:Intel\u00ae Graphics Software", "Intel\u00ae Graphics Software", True, "IntelGraphicsSoftware.exe -s"),
    ("run:HKLM:32:X-VPN", "X-VPN", False, "X-VPN.exe"),
    ("uwp:33C30B79.HyperXNGenuity_0a78dr3hq0pvt:hyperx.ngenuity2.startup", "HyperXNGenuity", False, "HyperX NGenuity"),
    ("uwp:AD2F1837.HPPCHardwareDiagnosticsWindows_v10z8vjag6ke6:HPCDXSupportWnsRegistration", "HPPCHardwareDiagnosticsWindows", True, "HP PC Hardware Diagnostics"),
    ("uwp:AD2F1837.myHP_v10z8vjag6ke6:HPAudioSwitch", "myHP", True, "myHP"),
    ("uwp:Microsoft.YourPhone_8wekyb3d8bbwe:YourPhone.Start", "YourPhone", True, "Phone Link"),
    ("uwp:MicrosoftWindows.CrossDevice_cw5n1h2txyewy:CrossDevice.Start", "CrossDevice", True, "Cross Device"),
    ("uwp:MSTeams_8wekyb3d8bbwe:TeamsTfwStartupTask", "MSTeams", False, "Microsoft Teams"),
    ("uwp:SpotifyAB.SpotifyMusic_zpdnekdrzrea0:SpotifyLauncher", "SpotifyMusic", True, "Spotify"),
]

# Displays as S2 established them (DECISIONS 7): internal 165 Hz panel and the 200 Hz USB-C monitor on the Intel iGPU,
# the 60 Hz HDMI screen on the RTX.
FIX_DEMO_DISPLAYS = [
    {"device": "\\\\.\\DISPLAY1", "name": "BOE0B9F (internal)", "adapter": "Intel(R) UHD Graphics", "adapter_vendor": "intel",
     "output_tech": "internal", "internal": True, "width": 1920, "height": 1080, "hz": 165, "max_hz": 165, "rates": [60, 144, 165],
     "primary": False},
    {"device": "\\\\.\\DISPLAY2", "name": "Generic PnP Monitor", "adapter": "Intel(R) UHD Graphics", "adapter_vendor": "intel",
     "output_tech": "displayport_external", "internal": False, "width": 1920, "height": 1080, "hz": 200, "max_hz": 200,
     "rates": [60, 120, 144, 165, 200], "primary": True},
    {"device": "\\\\.\\DISPLAY5", "name": "Generic PnP Monitor", "adapter": "NVIDIA GeForce RTX 4060 Laptop GPU",
     "adapter_vendor": "nvidia", "output_tech": "hdmi", "internal": False, "width": 1920, "height": 1080, "hz": 60, "max_hz": 60,
     "rates": [59, 60], "primary": False},
]

FIX_DEMO_PROGRAMS = ["HP Connection Optimizer", "HP Documentation", "Microsoft OneDrive", "Sophos Connect", "HP Privacy Settings"]

# Startup entries VOLT never proposes to disable (security tray, audio jack detection, HP Fn keys).
FIX_STARTUP_KEEP = re.compile(r"(?i)securityhealth|windowsdefender|rtkaud|realtek|hpseu|system event utility|nvidia|ctfmon|nahimic|waves")
# His explicit wish: these stay out of startup (AUTO).
FIX_STARTUP_HIS = re.compile(r"(?i)epic\s*games|epicgameslauncher|curseforge|ngenuity|msteams|\bteams\b")

# Services from the measured-hog / low-value list (S10). (name, target start, why en, why pt)
FIX_SERVICE_HOGS = [
    ("MapsBroker", "manual", "Offline maps for the Maps app. Starts at boot for nothing on a gaming PC.",
     "Mapas offline do app Mapas. Inicia com o Windows sem necessidade num PC de jogos."),
    ("TrkWks", "manual", "Repairs shortcuts across NTFS drives on a network. Not needed at home.",
     "Conserta atalhos entre unidades NTFS em rede. Desnecessário em casa."),
    ("PcaSvc", "manual", "Compatibility popups for old installers. Marginal.",
     "Avisos de compatibilidade para instaladores antigos. Ganho marginal."),
    ("HPAppHelperCap", "manual", "HP helper service (HSA). Not needed for VOLT or Windows.",
     "Serviço auxiliar da HP (HSA). Não é necessário para o VOLT nem para o Windows."),
    ("HPDiagsCap", "manual", "HP diagnostics helper (HSA). Runs in the background all the time.",
     "Auxiliar de diagnóstico da HP (HSA). Fica rodando em segundo plano o tempo todo."),
    ("HPNetworkCap", "manual", "HP network helper (HSA). You are on a cable, it has little to do.",
     "Auxiliar de rede da HP (HSA). Você usa cabo, ele tem pouco a fazer."),
    ("HPSysInfoCap", "manual", "HP system info helper (HSA).", "Auxiliar de informações do sistema da HP (HSA)."),
    ("HPOmenCap", "manual", "OMEN Gaming Hub leftover service. OMEN Hub is uninstalled.",
     "Serviço que sobrou do OMEN Gaming Hub, que já foi desinstalado."),
    ("dmwappushservice", None, "", ""),  # listed only so it is never touched (work MDM enrollment)
]

# Registry leftovers from old tweak guides: (name, hive, path, value name, windows default (None = absent), why en, why pt)
FIX_LEFTOVERS = [
    ("system_responsiveness", "HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
     "SystemResponsiveness", 20, "Values below 10 are clamped to 20 by Windows anyway (Microsoft docs).",
     "Valores abaixo de 10 viram 20 de qualquer jeito (documentação da Microsoft)."),
    ("network_throttling", "HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
     "NetworkThrottlingIndex", 10, "Turning it off raised network driver latency in independent tests; no game gain (UDP).",
     "Desligar aumentou a latência do driver de rede em testes independentes; jogos usam UDP, sem ganho."),
    ("win32_priority", "HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation", 2,
     "Old guides change the CPU time slice; no reliable gaming gain, and 24H2 changed the table.",
     "Guias antigos mudam a fatia de tempo da CPU; sem ganho confiável, e o 24H2 mudou a tabela."),
    ("global_timer_requests", "HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel",
     "GlobalTimerResolutionRequests", None, "Makes every timer request system wide (more power use) without a pinned request it does little.",
     "Faz todo pedido de timer valer para o sistema todo (gasta mais energia); sem um pedido fixo faz pouco."),
    ("overlay_test_mode", "HKLM", r"SOFTWARE\Microsoft\Windows\Dwm", "OverlayTestMode", None,
     "Old MPO switch; reportedly no longer works and can break low latency flip modes.",
     "Chave antiga de MPO; segundo relatos não funciona mais e pode atrapalhar os modos de baixa latência."),
    ("disable_overlays", "HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "DisableOverlays", None,
     "Turns MPO off. Only a troubleshooting step for flicker; it can break VRR.",
     "Desliga o MPO. Só serve para resolver tremulação; pode quebrar o VRR."),
    ("spectre_override", "HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management",
     "FeatureSettingsOverride", None, "Disables CPU security mitigations; FACEIT needs them and gains are single digit at best.",
     "Desliga proteções de segurança da CPU; o FACEIT exige e o ganho é de poucos por cento no máximo."),
    ("spectre_override_mask", "HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management",
     "FeatureSettingsOverrideMask", None, "Pairs with FeatureSettingsOverride.", "Faz par com FeatureSettingsOverride."),
]
FIX_LEFTOVER_OWNER = {"global_timer_requests": "timer_global", "disable_overlays": "mpo_off"}
FIX_BCD_LEFTOVERS = ("useplatformclock", "disabledynamictick", "useplatformtick", "tscsyncpolicy")

FIX_HP_COMMANDS = {  # (command, commandtype) -> output size. Anything else is refused (S2: never write unknown types).
    (0x20008, 0x28): 128, (0x20008, 0x21): 4, (0x20008, 0x22): 0, (0x20008, 0x10): 4, (0x20008, 0x1A): 0,
    (0x20008, 0x26): 4, (0x20008, 0x27): 0, (0x20008, 0x2D): 128, (0x20008, 0x23): 4, (0x1, 0x0F): 4, (0x1, 0x52): 4,
}
_FIX_CACHE = {}


def fix_hash(text):
    return hashlib.sha1(str(text).lower().encode("utf-8", "replace")).hexdigest()[:10]


def _fix_cached(key, ttl, fn):
    c = _FIX_CACHE.get(key)
    if c and time.time() - c[0] < ttl:
        return c[1]
    try:
        v = fn()
    except Exception as e:
        log("fixes: %s probe failed: %s" % (key, e), level="warn")
        v = None
    _FIX_CACHE[key] = (time.time(), v)
    return v


def fix_invalidate():
    _FIX_CACHE.clear()


# ---------------------------------------------------------------------------
# Facts (probe when available, his fixture-like demo data otherwise)
# ---------------------------------------------------------------------------

def _fix_probe_or_demo(name, probe, demo):
    """Real probe on Windows; in demo / Linux use the probe if B1 provides demo data, else the embedded demo."""
    def go():
        try:
            v = probe()
            if v is not None and (v or not (DEMO or not IS_WIN)):
                return v
        except Exception as e:
            if IS_WIN and not DEMO:
                log("fixes: probe %s failed: %s" % (name, e), level="warn")
        return demo() if (DEMO or not IS_WIN) else []
    return _fix_cached(name, 30, go)


def fix_games():
    return _fix_probe_or_demo("games", lambda: games_list(), lambda: [
        {"id": "steam:%s" % a, "name": n, "exe": e, "source": "Steam", "appid": a, "folder": os.path.dirname(e)}
        for n, e, a in FIX_DEMO_GAMES]) or []


def fix_startup_list():
    return _fix_probe_or_demo("startup", lambda: startup_entries(), lambda: [
        {"id": i, "name": n, "enabled": en, "command": c, "exe": "", "location": i.split(":")[1] if ":" in i else "",
         "kind": i.split(":")[0]} for i, n, en, c in FIX_DEMO_STARTUP]) or []


def fix_displays():
    return _fix_probe_or_demo("displays", lambda: display_paths(), lambda: copy.deepcopy(FIX_DEMO_DISPLAYS)) or []


def fix_programs():
    return _fix_probe_or_demo("programs", lambda: [p.get("name") for p in (programs_list() or [])] +
                              [a.get("name") for a in (appx_list() or [])],
                              lambda: list(FIX_DEMO_PROGRAMS)) or []


def fix_leftover_bcd():
    if DEMO or not IS_WIN:
        return []
    out = []
    for it in _fix_cached("leftovers", 60, lambda: leftovers_scan()) or []:
        iid = str(it.get("id", "")).lower()
        for name in FIX_BCD_LEFTOVERS:
            if iid.endswith(name) and it.get("found"):
                out.append({"name": name, "value": it.get("value")})
    return out


# ---------------------------------------------------------------------------
# HAGS: real state via D3DKMTQueryAdapterInfo(KMTQAITYPE_WDDM_2_7_CAPS), registry fallback
# ---------------------------------------------------------------------------

def fix_hags_caps():
    """{ok, supported, enabled, default, source}. Read-only best effort (Microsoft marks the struct system use)."""
    if DEMO or not IS_WIN:
        return {"ok": True, "supported": True, "enabled": True, "default": True, "source": "demo"}
    return _fix_cached("hags", 60, _fix_hags_real) or {"ok": False, "source": "error"}


def _fix_hags_real():
    from ctypes import byref, c_int32, c_uint32, c_void_p, cast, POINTER, Structure

    class LUID(Structure):
        _fields_ = [("LowPart", c_uint32), ("HighPart", c_int32)]

    class ADAPTERINFO(Structure):
        _fields_ = [("hAdapter", c_uint32), ("AdapterLuid", LUID), ("NumOfSources", c_uint32),
                    ("bPrecisePresentRegionsPreferred", c_int32)]

    class ENUM2(Structure):
        _fields_ = [("NumAdapters", c_uint32), ("pAdapters", POINTER(ADAPTERINFO))]

    class QAI(Structure):
        _fields_ = [("hAdapter", c_uint32), ("Type", c_int32), ("pPrivateDriverData", c_void_p),
                    ("PrivateDriverDataSize", c_uint32)]

    class CLOSE(Structure):
        _fields_ = [("hAdapter", c_uint32)]

    gdi = ctypes.WinDLL("gdi32")
    e = ENUM2(0, None)
    if gdi.D3DKMTEnumAdapters2(byref(e)) != 0 or e.NumAdapters == 0:
        return {"ok": False, "source": "d3dkmt"}
    arr = (ADAPTERINFO * e.NumAdapters)()
    e.pAdapters = cast(arr, POINTER(ADAPTERINFO))
    if gdi.D3DKMTEnumAdapters2(byref(e)) != 0:
        return {"ok": False, "source": "d3dkmt"}
    sup = en = dflt = False
    seen = 0
    for i in range(e.NumAdapters):
        caps = c_uint32(0)
        q = QAI(arr[i].hAdapter, 70, cast(byref(caps), c_void_p), 4)  # 70 = KMTQAITYPE_WDDM_2_7_CAPS
        st = gdi.D3DKMTQueryAdapterInfo(byref(q))
        try:
            gdi.D3DKMTCloseAdapter(byref(CLOSE(arr[i].hAdapter)))
        except Exception:
            pass
        v = caps.value
        if st == 0 and (v & ~0xF) == 0:  # only 4 defined bits; anything else means the call meant something else
            seen += 1
            sup = sup or bool(v & 1)
            en = en or bool(v & 2)
            dflt = dflt or bool(v & 4)
    if not seen:
        return {"ok": False, "source": "d3dkmt"}
    return {"ok": True, "supported": sup, "enabled": en, "default": dflt, "source": "d3dkmt"}


# ---------------------------------------------------------------------------
# HP WMI BIOS interface (Performance mode, max fans). Whitelisted commands only. EXPERIMENTAL.
# ---------------------------------------------------------------------------

_FIX_HP_PS = r"""
$ErrorActionPreference = 'Stop'
try {
  $ns = 'root\wmi'
  $m = Get-CimInstance -Namespace $ns -ClassName hpqBIntM | Select-Object -First 1
  $c = Get-CimClass -Namespace $ns -ClassName hpqBDataIn
  $data = [byte[]]@()
  if ($env:VOLT_ARG_DATA) { $data = [byte[]]($env:VOLT_ARG_DATA -split ',' | ForEach-Object { [byte][int]$_ }) }
  $p = @{Sign = [byte[]](0x53,0x45,0x43,0x55); Command = [uint32]$env:VOLT_ARG_CMD; CommandType = [uint32]$env:VOLT_ARG_TYPE; Size = [uint32]$data.Length}
  if ($data.Length) { $p.hpqBData = $data }
  $i = New-CimInstance -CimClass $c -ClientOnly -Property $p
  $r = Invoke-CimMethod -InputObject $m -MethodName ('hpqBIOSInt' + $env:VOLT_ARG_OUT) -Arguments @{InData = $i}
  $o = $r.OutData
  $bytes = @()
  if ($o.Data) { $bytes = [int[]]$o.Data }
  [pscustomobject]@{ok = $true; rc = [int]$o.rwReturnCode; data = $bytes} | ConvertTo-Json -Compress
} catch { [pscustomobject]@{ok = $false; err = $_.Exception.Message} | ConvertTo-Json -Compress }
"""


def fix_hp_bios(command, ctype, data=None):
    """One whitelisted HP BIOS WMI call. Returns {ok, rc, data:[ints], err}."""
    out_size = FIX_HP_COMMANDS.get((command, ctype))
    if out_size is None:
        return {"ok": False, "err": "command not on VOLT's whitelist"}
    data = list(data if data is not None else [0, 0, 0, 0])
    # write command types (profile, GPU power, max fan, trigger) never reach the firmware in a dry run
    if DEMO or not IS_WIN or (DRY_RUN and ctype in (0x10, 0x1A, 0x22, 0x27)):
        return {"ok": True, "rc": 0, "data": _fix_hp_demo(command, ctype, data), "demo": True}
    env = {"VOLT_ARG_CMD": str(command), "VOLT_ARG_TYPE": str(ctype), "VOLT_ARG_OUT": str(out_size),
           "VOLT_ARG_DATA": ",".join(str(int(b) & 0xFF) for b in data)}
    try:
        r = ps_json(_FIX_HP_PS, timeout=30, env=env) or {}
    except Exception as e:
        r = {"ok": False, "err": str(e)}
    d = r.get("data")
    if isinstance(d, int):
        d = [d]
    r["data"] = d or []
    if r.get("ok") and r.get("rc") not in (0, None):
        r["ok"] = False
        r["err"] = "BIOS return code %s" % r.get("rc")
    return r


_FIX_HP_PS_BATCH = r"""
$ErrorActionPreference = 'Stop'
$out = @()
try {
  $ns = 'root\wmi'
  $m = Get-CimInstance -Namespace $ns -ClassName hpqBIntM | Select-Object -First 1
  $c = Get-CimClass -Namespace $ns -ClassName hpqBDataIn
} catch { [pscustomobject]@{ok = $false; err = $_.Exception.Message} | ConvertTo-Json -Compress; return }
foreach ($spec in ($env:VOLT_ARG_BATCH -split ';')) {
  $f = $spec -split ':'
  try {
    $data = [byte[]](0,0,0,0)
    $p = @{Sign = [byte[]](0x53,0x45,0x43,0x55); Command = [uint32]$f[0]; CommandType = [uint32]$f[1]; Size = [uint32]4; hpqBData = $data}
    $i = New-CimInstance -CimClass $c -ClientOnly -Property $p
    $r = Invoke-CimMethod -InputObject $m -MethodName ('hpqBIOSInt' + $f[2]) -Arguments @{InData = $i}
    $o = $r.OutData
    $bytes = @()
    if ($o.Data) { $bytes = [int[]]$o.Data }
    $out += [pscustomobject]@{ok = $true; rc = [int]$o.rwReturnCode; data = $bytes}
  } catch { $out += [pscustomobject]@{ok = $false; err = $_.Exception.Message} }
}
[pscustomobject]@{ok = $true; results = $out} | ConvertTo-Json -Compress -Depth 4
"""


def fix_hp_bios_batch(calls):
    """Several whitelisted READ calls in one PowerShell run (probe). Returns a list of results like fix_hp_bios."""
    calls = [(c, t) for c, t in calls if (c, t) in FIX_HP_COMMANDS]
    if DEMO or not IS_WIN:
        return [fix_hp_bios(c, t) for c, t in calls]
    spec = ";".join("%d:%d:%d" % (c, t, FIX_HP_COMMANDS[(c, t)]) for c, t in calls)
    try:
        r = ps_json(_FIX_HP_PS_BATCH, timeout=60, env={"VOLT_ARG_BATCH": spec}) or {}
    except Exception as e:
        r = {"ok": False, "err": str(e)}
    if not r.get("ok"):
        return [{"ok": False, "err": r.get("err") or "no HP BIOS WMI interface"} for _ in calls]
    res = r.get("results")
    if isinstance(res, dict):
        res = [res]
    res = list(res or [])
    out = []
    for k in range(len(calls)):
        x = dict(res[k]) if k < len(res) and isinstance(res[k], dict) else {"ok": False, "err": "missing result"}
        d = x.get("data")
        x["data"] = [d] if isinstance(d, int) else (d or [])
        if x.get("ok") and x.get("rc") not in (0, None):
            x["ok"] = False
            x["err"] = "BIOS return code %s" % x.get("rc")
        out.append(x)
    return out


def _fix_hp_demo(command, ctype, data):
    sim = _jr_sim() if DRY_RUN else {}
    if ctype == 0x28:
        return [0, 0, 0, 1, 1, 0, 0, 7, 0] + [0] * 119
    if ctype == 0x21:
        return list(sim.get("hp_demo_gpu", [0, 1, 1, 87]))
    if ctype == 0x26:
        return [1 if sim.get("hp_demo_fanmax") else 0, 0, 0, 0]
    if ctype == 0x22:
        _jr_sim_set("hp_demo_gpu", [int(data[0]), int(data[1]), int(data[2]), int(data[3])])
        return []
    if ctype == 0x27:
        _jr_sim_set("hp_demo_fanmax", bool(data[0]))
        return []
    if ctype == 0x0F:
        return [1, 0, 0, 0]
    if ctype == 0x2D:
        return [28, 30] + [0] * 126
    return [0, 0, 0, 0]


def fix_hp_probe():
    """Read-only probe of the HP interface (design data, GPU power, fan max, charger). Cached 5 min."""
    def go():
        if IS_WIN and not DEMO:
            try:
                hw = hw_detect() or {}
            except Exception:
                hw = {}
            if "hp" not in (str(hw.get("model", "")) + " " + str(hw.get("board", ""))).lower() and "omen" not in str(hw.get("model", "")).lower():
                return {"present": False, "reason": "not an HP machine"}
        d, g, f, a = fix_hp_bios_batch([(0x20008, 0x28), (0x20008, 0x21), (0x20008, 0x26), (0x1, 0x0F)])
        if not d.get("ok"):
            return {"present": False, "reason": d.get("err") or "no HP BIOS WMI interface"}
        data = d.get("data") or []
        gp = (g.get("data") or [None] * 4) if g.get("ok") else None
        return {"present": True, "thermal_policy": data[3] if len(data) > 3 else None,
                "sw_fan_control": bool(data[4] & 1) if len(data) > 4 else None,
                "gpu_power": gp[:4] if gp else None,
                "fan_max": (bool((f.get("data") or [0])[0]) if f.get("ok") else None),
                "adapter": ((a.get("data") or [None])[0] if a.get("ok") else None), "demo": bool(d.get("demo"))}
    return _fix_cached("hp_probe", 300, go) or {"present": False, "reason": "probe failed"}


# ---------------------------------------------------------------------------
# NIC advanced properties (Realtek EEE / Green Ethernet) through PowerShell, language neutral keywords
# ---------------------------------------------------------------------------

_FIX_NIC_READ = r"""
$ErrorActionPreference = 'SilentlyContinue'
$a = Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.MediaType -eq '802.3' } | Sort-Object { [int64]$_.ReceiveLinkSpeed } -Descending | Select-Object -First 1
if (-not $a) { [pscustomobject]@{ok = $true; nic = $null} | ConvertTo-Json -Compress; return }
$props = Get-NetAdapterAdvancedProperty -Name $a.Name -AllProperties
$out = @{}
foreach ($kw in ($env:VOLT_ARG_KWS -split ',')) {
  $p = $props | Where-Object { $_.RegistryKeyword -eq $kw } | Select-Object -First 1
  if ($p) { $out[$kw] = [string](@($p.RegistryValue)[0]) } else { $out[$kw] = $null }
}
[pscustomobject]@{ok = $true; nic = $a.Name; desc = $a.InterfaceDescription; values = $out} | ConvertTo-Json -Compress -Depth 4
"""
_FIX_NIC_WRITE = r"""
$ErrorActionPreference = 'Stop'
try {
  Set-NetAdapterAdvancedProperty -Name $env:VOLT_ARG_NIC -RegistryKeyword $env:VOLT_ARG_KW -RegistryValue $env:VOLT_ARG_VAL
  [pscustomobject]@{ok = $true} | ConvertTo-Json -Compress
} catch { [pscustomobject]@{ok = $false; err = $_.Exception.Message} | ConvertTo-Json -Compress }
"""
FIX_NIC_KEYWORDS = ("*EEE", "EnableGreenEthernet", "AdvancedEEE", "PowerSavingMode")


def fix_nic_info():
    def go():
        if DEMO or not IS_WIN:
            return {"nic": "Ethernet", "desc": "Realtek Gaming GbE Family Controller", "realtek": True,
                    "values": {"*EEE": "1", "EnableGreenEthernet": "1", "AdvancedEEE": None, "PowerSavingMode": None}}
        r = ps_json(_FIX_NIC_READ, timeout=40, env={"VOLT_ARG_KWS": ",".join(FIX_NIC_KEYWORDS)}) or {}
        if not r.get("nic"):
            return {"nic": None}
        return {"nic": r.get("nic"), "desc": r.get("desc"), "realtek": "realtek" in str(r.get("desc", "")).lower(),
                "values": r.get("values") or {}}
    return _fix_cached("nic", 60, go) or {"nic": None}


# ---------------------------------------------------------------------------
# Timer resolution helper (detached process; journaled as a temporary change)
# ---------------------------------------------------------------------------

def _fix_pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if HAVE_PSUTIL:
        try:
            return psutil.pid_exists(pid)
        except Exception:
            pass
    if IS_WIN:
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = ctypes.c_void_p
            k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int32, ctypes.c_uint32]
            h = k32.OpenProcess(0x00100000 | 0x1000, 0, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.WaitForSingleObject.restype = ctypes.c_uint32
            r = k32.WaitForSingleObject(h, 0)
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle(h)
            return r == 0x102  # WAIT_TIMEOUT = still running
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def fix_timer_state():
    st = read_json(FIX_TIMER_STATE, None)
    if not st or not _fix_pid_alive(st.get("pid")) or st.get("status") != "0x00000000":
        return {"pinned": False}
    return {"pinned": True, "pid": st.get("pid"), "actual_ms": st.get("actual_ms"), "requested_ms": st.get("requested_ms"),
            "throttling_optout": st.get("throttling_optout")}


def _fix_self_path():
    try:
        return os.path.abspath(__file__)
    except NameError:
        return os.path.join(BASE_DIR, "volt.py")


def fix_timer_start():
    cur = fix_timer_state()
    if cur.get("pinned"):
        return True, ""
    try:
        if os.path.exists(FIX_TIMER_STOP):
            os.remove(FIX_TIMER_STOP)
        if os.path.exists(FIX_TIMER_STATE):
            os.remove(FIX_TIMER_STATE)
    except OSError:
        pass
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    cmd = [exe, _fix_self_path(), "--timer-helper", "--parent-pid", str(os.getpid())]
    base_flags = CREATE_NO_WINDOW | 0x00000200  # CREATE_NEW_PROCESS_GROUP
    proc = None
    last = ""
    for flags in (base_flags | 0x01000000, base_flags):  # try CREATE_BREAKAWAY_FROM_JOB first
        try:
            proc = subprocess.Popen(cmd, creationflags=flags, close_fds=True, cwd=BASE_DIR, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            break
        except OSError as e:
            last = str(e)
            proc = None
    if proc is None:
        return False, "could not start the helper: %s" % last
    deadline = time.time() + 8
    while time.time() < deadline:
        st = read_json(FIX_TIMER_STATE, None)
        if st and st.get("status"):
            if st.get("status") == "0x00000000":
                return True, ""
            return False, "NtSetTimerResolution returned %s" % st.get("status")
        if proc.poll() is not None:
            return False, "helper exited with code %s" % proc.returncode
        time.sleep(0.2)
    return False, "helper did not report in 8 s"


def fix_timer_stop():
    st = read_json(FIX_TIMER_STATE, None) or {}
    pid = st.get("pid")
    try:
        with open(FIX_TIMER_STOP, "w", encoding="utf-8") as f:
            f.write(now_iso())
    except OSError:
        pass
    deadline = time.time() + 4
    while pid and _fix_pid_alive(pid) and time.time() < deadline:
        time.sleep(0.2)
    if pid and _fix_pid_alive(pid):
        try:
            process_kill(int(pid))
        except Exception as e:
            log("timer helper kill failed: %s" % e, level="warn")
    try:
        if os.path.exists(FIX_TIMER_STATE):
            os.remove(FIX_TIMER_STATE)
    except OSError:
        pass
    return (not (pid and _fix_pid_alive(pid))), ""


def timer_helper_main():
    """Body of `volt.py --timer-helper`: opt out of timer power throttling, request ~0.5 ms with an NTSTATUS check,
    write DATA_DIR/timer_helper.json, then wait until unpinned (stop file, state file removed or parent gone)."""
    state = {"pid": os.getpid(), "parent": int(getattr(ARGS, "parent_pid", 0) or 0), "started": now_iso(), "status": None}
    if not IS_WIN:
        state.update(status="0xC00000BB", error="not Windows")  # STATUS_NOT_SUPPORTED
        write_json(FIX_TIMER_STATE, state)
        return 2
    try:
        from ctypes import byref, c_int32, c_uint32, c_ubyte, c_void_p, POINTER, Structure

        class PPTS(Structure):  # PROCESS_POWER_THROTTLING_STATE, 12 bytes
            _fields_ = [("Version", c_uint32), ("ControlMask", c_uint32), ("StateMask", c_uint32)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        nt = ctypes.WinDLL("ntdll")
        k32.GetCurrentProcess.restype = c_void_p
        k32.SetProcessInformation.argtypes = [c_void_p, c_int32, c_void_p, c_uint32]
        k32.SetProcessInformation.restype = c_int32
        pts = PPTS(1, 0x1 | 0x4, 0)  # EXECUTION_SPEED | IGNORE_TIMER_RESOLUTION, both explicitly OFF
        state["throttling_optout"] = bool(k32.SetProcessInformation(k32.GetCurrentProcess(), 4, byref(pts), ctypes.sizeof(pts)))
        nt.NtQueryTimerResolution.argtypes = [POINTER(c_uint32), POINTER(c_uint32), POINTER(c_uint32)]
        nt.NtQueryTimerResolution.restype = c_int32
        nt.NtSetTimerResolution.argtypes = [c_uint32, c_ubyte, POINTER(c_uint32)]
        nt.NtSetTimerResolution.restype = c_int32
        coarse, fine, cur = c_uint32(0), c_uint32(0), c_uint32(0)
        nt.NtQueryTimerResolution(byref(coarse), byref(fine), byref(cur))
        desired = max(int(fine.value or 0), FIX_TIMER_TARGET_100NS)
        actual = c_uint32(0)
        st = nt.NtSetTimerResolution(desired, 1, byref(actual)) & 0xFFFFFFFF
        state.update(status="0x%08X" % st, requested_ms=desired / 10000.0, actual_ms=round(actual.value / 10000.0, 4),
                     hw_finest_ms=fine.value / 10000.0, before_ms=cur.value / 10000.0)
        write_json(FIX_TIMER_STATE, state)
        if st != 0:
            return 3
        parent = state["parent"]
        while True:
            time.sleep(1.0)
            if os.path.exists(FIX_TIMER_STOP) or not os.path.exists(FIX_TIMER_STATE):
                break
            if parent and not _fix_pid_alive(parent):
                break
        nt.NtSetTimerResolution(desired, 0, byref(actual))
    except Exception as e:
        state.update(status=state.get("status") or "0xC0000001", error=str(e))
        try:
            write_json(FIX_TIMER_STATE, state)
        except Exception:
            pass
        return 4
    try:
        if os.path.exists(FIX_TIMER_STATE):
            os.remove(FIX_TIMER_STATE)
        if os.path.exists(FIX_TIMER_STOP):
            os.remove(FIX_TIMER_STOP)
    except OSError:
        pass
    return 0


# ---------------------------------------------------------------------------
# Special ops called by the journal op layer (real Windows; DRY_RUN never reaches here)
# ---------------------------------------------------------------------------

def fix_special_read(kind, op):
    if kind == "hiberfile":
        h = hibernate_info() or {}
        if h.get("enabled") is None:
            return False, None
        return True, {"enabled": bool(h.get("enabled")), "type": h.get("type"), "size": h.get("size")}
    if kind == "nic_prop":
        info = fix_nic_info()
        if not info.get("nic"):
            return True, None
        return True, (info.get("values") or {}).get(op["keyword"])
    if kind == "hp_perf":
        gp = (fix_hp_probe() or {}).get("gpu_power")
        if not gp or len(gp) < 2 or gp[0] is None:
            return False, None
        return True, {"thermal": settings_get("hp_thermal_by_volt", "default"), "ctgp": int(gp[0]), "ppab": int(gp[1])}
    if kind == "hp_fanmax":
        fm = (fix_hp_probe() or {}).get("fan_max")
        if fm is None:
            return False, None
        return True, bool(fm)
    if kind == "timer_pin":
        return True, fix_timer_state()
    return False, None


def fix_special_write(kind, op, value, before=None):
    if kind == "hiberfile":
        pc = sys_exe("powercfg")
        if not value.get("enabled"):
            rc, out, err = run([pc, "/hibernate", "off"], timeout=60)
            return rc == 0, (err or out)[:200]
        rc, out, err = run([pc, "/hibernate", "on"], timeout=60)
        if rc != 0:
            return False, (err or out)[:200]
        t = "reduced" if value.get("type") == "reduced" else "full"
        rc, out, err = run([pc, "/hibernate", "/type", t], timeout=60)
        if rc != 0 and t == "reduced":
            run([pc, "/hibernate", "/size", "0"], timeout=60)
            rc, out, err = run([pc, "/hibernate", "/type", t], timeout=60)
        return rc == 0, (err or out)[:200]
    if kind == "nic_prop":
        nic = op.get("nic") or (fix_nic_info() or {}).get("nic")
        if not nic or value is None:
            return False, "no wired adapter or property"
        r = ps_json(_FIX_NIC_WRITE, timeout=60, env={"VOLT_ARG_NIC": nic, "VOLT_ARG_KW": op["keyword"], "VOLT_ARG_VAL": str(value)}) or {}
        _FIX_CACHE.pop("nic", None)
        return bool(r.get("ok")), str(r.get("err") or "")[:200]
    if kind == "hp_perf":
        perf = value.get("thermal") == "performance"
        # Read the GPU power block FIRST: its 4th byte (GPU slowdown temperature) is sent back unchanged. If it cannot
        # be read, nothing is sent at all (a 0 there was the old fallback: unknown firmware behavior).
        g = fix_hp_bios(0x20008, 0x21)
        gd = list(g.get("data") or []) if g.get("ok") else []
        peak = safe_int(gd[3], 0) if len(gd) > 3 else 0
        if not peak or not 0 < peak < 120:
            return False, "could not read the GPU power state from the HP BIOS; nothing was sent"
        fix_hp_bios(0x20008, 0x10)  # fan count "trigger", the kernel driver calls it before profile writes
        r1 = fix_hp_bios(0x20008, 0x1A, [0xFF, 0x31 if perf else 0x30, 0, 0])
        r2 = fix_hp_bios(0x20008, 0x22, [int(value.get("ctgp", 0)), int(value.get("ppab", 1)), 1, int(peak)])
        if r1.get("ok"):
            settings_set("hp_thermal_by_volt", "performance" if perf else "default")
        _FIX_CACHE.pop("hp_probe", None)
        ok = bool(r1.get("ok") and r2.get("ok"))
        return ok, "" if ok else str(r1.get("err") or r2.get("err") or "BIOS call failed")[:200]
    if kind == "hp_fanmax":
        r = fix_hp_bios(0x20008, 0x27, [1 if value else 0, 0, 0, 0])
        _FIX_CACHE.pop("hp_probe", None)
        return bool(r.get("ok")), str(r.get("err") or "")[:200]
    if kind == "timer_pin":
        if (value or {}).get("pinned"):
            return fix_timer_start()
        return fix_timer_stop()
    return False, "unsupported"


# ---------------------------------------------------------------------------
# Dynamic catalog items
# ---------------------------------------------------------------------------

def fix_dynamic_items(ctx):
    """Catalog specs generated from the facts in ctx (see 30_catalog _cat_context)."""
    out = []
    gpu = ctx.get("dgpu_name") or "RTX"
    for g in ctx.get("games") or []:
        exe = g.get("exe")
        if not exe:
            continue
        h = fix_hash(exe)
        name = g.get("name") or os.path.basename(exe)
        out.append(cat_spec(
            id="game_gpu_pref:" + h, area="gpu", verdict="AUTO", family="game_gpu_pref", dynamic=True, impact=8,
            title=L("Run %s on the %s" % (name, gpu), "Rodar %s na %s" % (name, gpu)),
            what=L("Sets this game to 'High performance' in Windows graphics settings, the same switch as Settings > Display > Graphics.",
                   "Coloca este jogo em 'Alto desempenho' nas configurações gráficas do Windows, o mesmo botão de Configurações > Tela > Elementos gráficos."),
            param=L("Which GPU renders the game", "Qual GPU desenha o jogo"),
            why=L("On a hybrid laptop Windows can start small or unknown games on the Intel iGPU. Pinning them avoids that.",
                  "Num notebook híbrido o Windows pode abrir jogos pequenos ou desconhecidos na GPU Intel. Fixar evita isso."),
            ops=[cat_op_pair("HKCU", JR_GPU_PREF_PATH, exe, "GpuPreference", "2")],
            evidence=cat_ev("documented", ("Microsoft Support, graphics preference per app", "https://support.microsoft.com/windows")),
            expected=cat_exp("which_gpu", None, None, "", "exact",
                             L("Exact effect: the game runs on the dedicated GPU. FPS change is large only if it was on the iGPU.",
                               "Efeito exato: o jogo roda na GPU dedicada. O FPS só muda muito se ele estava na GPU integrada.")),
            measurable="exact", risk=cat_risk("none", L("None. Other per-app graphics options in the same value are kept.",
                                                        "Nenhum. As outras opções gráficas do app no mesmo valor são mantidas.")),
            needs=cat_needs(), profiles=["recommended", "competitive"],
            applicable=lambda c: (bool(c.get("hybrid_gpu")), L("Only one GPU detected: nothing to choose.", "Só uma GPU detectada: não há o que escolher.")),
            extra={"game": name, "exe": exe}))
        out.append(cat_spec(
            id="fse_off:" + h, area="games", verdict="OFFER", family="fse_off", dynamic=True, impact=2,
            title=L("Disable fullscreen optimizations for %s" % name, "Desativar otimizações de tela cheia em %s" % name),
            what=L("Sets the per-game compatibility flag 'Disable fullscreen optimizations' (DX9 to DX11 exclusive fullscreen only).",
                   "Marca a opção de compatibilidade 'Desativar otimizações de tela cheia' neste jogo (só DX9 a DX11 em tela cheia exclusiva)."),
            param=L("Present mode of the game (independent flip vs composed)", "Modo de apresentação do jogo (independent flip ou composto)"),
            why=L("Only worth it if a PresentMon capture shows the game running 'Composed'. Otherwise it changes nothing.",
                  "Só vale se uma captura do PresentMon mostrar o jogo como 'Composed'. Fora isso não muda nada."),
            ops=[cat_op_token("HKCU", JR_LAYERS_PATH, exe, "DISABLEDXMAXIMIZEDWINDOWEDMODE")],
            evidence=cat_ev("weak", ("valleyofdoom PC-Tuning", "https://github.com/valleyofdoom/PC-Tuning")),
            expected=cat_exp("frametime_ms", 0, None, "%", "estimate",
                             L("No published number for Windows 11 25H2. Verify the present mode with PresentMon before and after.",
                               "Sem número publicado para o Windows 11 25H2. Confira o modo de apresentação com o PresentMon antes e depois.")),
            measurable="needs_game_capture", risk=cat_risk("low", L("Slower alt-tab, overlays may misbehave.", "Alt-tab mais lento, sobreposições podem falhar.")),
            needs=cat_needs(relogin=False), profiles=[], extra={"game": name, "exe": exe, "restart_game": True}))
    for e in ctx.get("startup") or []:
        sid = e.get("id")
        if not sid:
            continue
        name = e.get("name") or sid
        hay = "%s %s" % (name, e.get("command") or "")
        if FIX_STARTUP_KEEP.search(hay):
            continue
        his = bool(FIX_STARTUP_HIS.search(hay))
        iid = "startup:" + fix_hash(sid)
        if not his and not e.get("enabled") and not ctx.get("journal_items", {}).get(iid):
            continue
        nice = _fix_startup_nice(name)
        why_en, why_pt = _fix_startup_why(hay, his)
        out.append(cat_spec(
            id=iid, area="startup", verdict="AUTO" if his else "OFFER", family="startup", dynamic=True, impact=3 if his else 2,
            title=L("Keep %s from starting with Windows" % nice, "Não abrir %s junto com o Windows" % nice),
            what=L("Turns off the startup entry the same way Task Manager does (the app stays installed).",
                   "Desliga a entrada de inicialização do mesmo jeito que o Gerenciador de Tarefas (o app continua instalado)."),
            param=L("Programs running in the background after logon", "Programas rodando em segundo plano depois do login"),
            why=L(why_en, why_pt), ops=[cat_op_startup(sid, name)],
            evidence=cat_ev("measured" if his else "documented"),
            expected=cat_exp("background_ram_cpu", None, None, "", "exact",
                             L("Frees what the app uses at idle (RAM and CPU wakeups). Small for FPS, real for boot time.",
                               "Libera o que o app usa parado (RAM e CPU). Pouco para FPS, real para o tempo de inicialização.")),
            measurable="exact", risk=cat_risk("none" if his else "low",
                                              L("You open it by hand when you need it.", "Você abre na mão quando precisar.")),
            needs=cat_needs(admin=":HKLM" in sid.upper()), profiles=["recommended", "competitive"] if his else ["competitive"],
            extra={"entry": name, "command": anonymize_path(e.get("command") or "")}))
    for name, start, why_en, why_pt in FIX_SERVICE_HOGS:
        if not start:
            continue
        info = (ctx.get("services") or {}).get(name)
        if not info or info.get("exists") is False:
            continue
        out.append(cat_spec(
            id="svc:" + name.lower(), area="services", verdict="OFFER", family="service", dynamic=True, impact=1,
            title=L("Set the service %s to Manual" % (info.get("display") or name), "Deixar o serviço %s em Manual" % (info.get("display") or name)),
            what=L("Changes the start type to Manual: Windows still starts it when something asks for it.",
                   "Muda o tipo de inicialização para Manual: o Windows ainda inicia quando algo pedir."),
            param=L("Background services at boot", "Serviços em segundo plano na inicialização"), why=L(why_en, why_pt),
            ops=[cat_op_service(name, start, stop=False)],
            evidence=cat_ev("documented", ("Microsoft, services guidance for Windows IoT Enterprise", "https://learn.microsoft.com/windows/iot/iot-enterprise/optimize/services")),
            expected=cat_exp("background_ram_cpu", None, None, "", "estimate",
                             L("Tiny. Fewer things starting at boot.", "Mínimo. Menos coisas iniciando com o Windows.")),
            measurable="not_performance", risk=cat_risk("low", L("Fully reversible.", "Totalmente reversível.")),
            needs=cat_needs(admin=True), profiles=["competitive"], extra={"service": name}))
    for lid, hive, path, vname, default, why_en, why_pt in FIX_LEFTOVERS:
        val = (ctx.get("leftover_values") or {}).get(lid)
        if not val:
            continue
        present = val.get("exists") and (default is None or safe_int(val.get("value")) != default)
        owner = FIX_LEFTOVER_OWNER.get(lid)
        if owner and ctx.get("journal_items", {}).get(owner):
            continue  # VOLT's own catalog item set it; not a leftover
        if not present and not ctx.get("journal_items", {}).get("leftover:" + lid):
            continue
        target = cat_op_reg(hive, path, vname, default, 4, allow_delete_banned=True) if default is not None else \
            cat_op_reg_del(hive, path, vname, allow_delete_banned=True)
        out.append(cat_spec(
            id="leftover:" + lid, area="system", verdict="OFFER", family="leftover", dynamic=True, impact=2,
            title=L("Put %s back to the Windows default" % vname, "Voltar %s ao padrão do Windows" % vname),
            what=L("An old tweak guide or tool changed this value. VOLT puts back the Windows default.",
                   "Algum guia ou programa antigo mudou este valor. O VOLT devolve o padrão do Windows."),
            param=L(vname), why=L(why_en, why_pt), ops=[target],
            evidence=cat_ev("documented", ("Microsoft Learn, MMCSS", "https://learn.microsoft.com/windows/win32/procthread/multimedia-class-scheduler-service")),
            expected=cat_exp("stability", None, None, "", "estimate", L("Removes a placebo or harmful leftover.", "Remove um resto placebo ou prejudicial.")),
            measurable="needs_reboot", risk=cat_risk("none", L("Returns to what Windows ships with.", "Volta ao que o Windows traz de fábrica.")),
            needs=cat_needs(admin=True, reboot=True), profiles=["recommended", "competitive"], extra={"leftover": vname}))
    for b in ctx.get("bcd_leftovers") or []:
        out.append(cat_spec(
            id="leftover:bcd_" + b["name"], area="system", verdict="OFFER", family="leftover", dynamic=True, impact=3,
            title=L("Remove the boot option %s" % b["name"], "Remover a opção de boot %s" % b["name"]),
            what=L("Deletes an old boot timer setting (bcdedit /deletevalue). VOLT never adds boot options.",
                   "Apaga um ajuste antigo de timer no boot (bcdedit /deletevalue). O VOLT nunca adiciona opções de boot."),
            param=L("Boot timer source", "Fonte de timer do boot"),
            why=L("Microsoft: these are for debugging. Forcing HPET makes timing calls much slower.",
                  "Microsoft: servem para depuração. Forçar o HPET deixa as chamadas de tempo bem mais lentas."),
            ops=[cat_op_bcd_delete(b["name"])],
            evidence=cat_ev("documented", ("Microsoft Learn, BCDEdit /set", "https://learn.microsoft.com/windows-hardware/drivers/devtest/bcdedit--set")),
            expected=cat_exp("frametime_ms", None, None, "", "estimate", L("Removes a known harmful leftover.", "Remove um resto sabidamente prejudicial.")),
            measurable="needs_reboot",
            risk=cat_risk("medium", L("Boot settings: if BitLocker / Device encryption is on, Windows may ask for the recovery key at the next start. Have the key (account.microsoft.com/devices/recoverykey) before applying.",
                                      "Ajuste de boot: se o BitLocker / Criptografia do dispositivo estiver ligado, o Windows pode pedir a chave de recuperação no próximo início. Tenha a chave (account.microsoft.com/devices/recoverykey) antes de aplicar.")),
            # Q2: never pre-checked. Windows 11 Home laptops often ship with Device encryption on, and a BCD change can
            # trigger BitLocker recovery; he opts in himself after reading the risk.
            needs=cat_needs(admin=True, reboot=True), profiles=[], extra={"bcd": b}))
    return out


def _fix_startup_nice(name):
    n = str(name)
    m = {"epicgameslauncher": "Epic Games Launcher", "electron.app.curseforge": "CurseForge", "hyperxngenuity": "HyperX NGenuity",
         "msteams": "Microsoft Teams", "lghub": "Logitech G HUB", "microsoft.lists": "Microsoft Lists (OneDrive sync service)",
         "spotifymusic": "Spotify", "yourphone": "Phone Link", "crossdevice": "Cross Device (Phone Link)",
         "hppchardwarediagnosticswindows": "HP PC Hardware Diagnostics", "myhp": "myHP", "org.openvpn.client": "OpenVPN Connect",
         "openvpn-gui": "OpenVPN GUI (old Sophos SSL VPN client)", "onedrive": "OneDrive"}
    return m.get(n.lower(), n)


def _fix_startup_why(hay, his):
    h = hay.lower()
    if his:
        return ("You asked to keep this one out of startup; app updates often turn it back on, so VOLT checks it every scan.",
                "Você pediu para este ficar fora da inicialização; atualizações costumam religar, então o VOLT confere a cada verificação.")
    if "onedrive.sync" in h or "microsoft.lists" in h:
        return ("Microsoft Lists sync service used 850 MB of RAM and about 3% CPU at idle on your PC. OneDrive keeps syncing your files.",
                "O serviço de sincronização do Microsoft Lists usou 850 MB de RAM e cerca de 3% de CPU parado no seu PC. O OneDrive continua sincronizando seus arquivos.")
    if "onedrive" in h:
        return ("OneDrive used 771 MB and about 5% CPU in your scan. Keep it if you rely on sync at logon (work exports): this is optional.",
                "O OneDrive usou 771 MB e cerca de 5% de CPU na sua verificação. Mantenha se depende da sincronização ao entrar (exports do trabalho): é opcional.")
    if "vpn" in h or "sophos" in h or "windscribe" in h:
        return ("VPN client. Keep the one you use for work at startup and open the others by hand.",
                "Cliente de VPN. Deixe na inicialização só o que você usa no trabalho e abra os outros na mão.")
    if "lghub" in h:
        return ("Logitech G HUB starts at logon although your mouse is a VXE. If your Logitech device keeps its profile on board, it does not need to run.",
                "O Logitech G HUB abre ao entrar, mas seu mouse é VXE. Se o aparelho Logitech guarda o perfil nele mesmo, não precisa rodar.")
    if "yourphone" in h or "crossdevice" in h:
        return ("Phone Link. Turning it off stops phone notifications and calls on the PC; keep it if you use that.",
                "Vincular ao Celular. Desligar para notificações e chamadas do celular no PC; mantenha se usa.")
    return ("Starts with Windows and stays in the background. Open it when you need it.",
            "Abre com o Windows e fica em segundo plano. Abra quando precisar.")


# ---------------------------------------------------------------------------
# /api/fixes: the dynamic part of the unified catalog (kept for UI pages that ask for it)
# ---------------------------------------------------------------------------

@route("GET", "/api/fixes")
def api_fixes_list(req):
    items = [i for i in cat_items() if i.get("dynamic")]
    return {"items": items, "count": len(items)}


@route("POST", "/api/fixes/apply")
def api_fixes_apply(req):
    ids = _jr_ids_from(getattr(req, "body", {}) or {})
    return job_submit("fixes_apply", L("Apply fixes", "Aplicar correções"), cat_apply, ids, exclusive=True)


@route("POST", "/api/fixes/undo")
def api_fixes_undo(req):
    ids = _jr_ids_from(getattr(req, "body", {}) or {})
    return job_submit("fixes_undo", L("Undo fixes", "Desfazer correções"), cat_revert, ids, exclusive=True)


