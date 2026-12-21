# ===========================================================================
# MODULE 70_tools.py
# ===========================================================================
# -*- coding: utf-8 -*-
# 70_tools.py  |  registry of OPTIONAL external tools (detect, version, official URL, purpose, anti-cheat note).
# VOLT works without any of them. Tools are only ever launched from paths this module detected itself
# (absolute, existing .exe), never from a path sent by the browser.
#
# Public: TOOLS_REGISTRY, tools_status(force=False), tools_find(id), tools_get(id), tools_documents_dir(),
#         tools_capframex_dirs(), tools_file_version(path), tools_launch(id)
# Routes: GET /api/tools ; POST /api/tools/launch {id}

TOOLS_REGISTRY = [
    {
        "id": "presentmon", "name": "PresentMon 2.6.0 (console)", "kind": "cli",
        "purpose": L("Records the time of every frame a game shows (frametimes), the basis of FPS and 1% low numbers.",
                     "Registra o tempo de cada quadro que o jogo mostra (frametimes), a base dos números de FPS e 1% low."),
        "uses": L("Game capture (Measure > Game) and the in-game Tune Lab A/B. VOLT runs it by itself, you do not open it.",
                  "Captura de jogo (Medir > Jogo) e o A/B do Tune Lab dentro do jogo. O VOLT roda sozinho, você não precisa abrir."),
        "url": "https://github.com/GameTechDev/PresentMon/releases/download/v2.6.0/PresentMon-2.6.0-x64.exe",
        "page": "https://github.com/GameTechDev/PresentMon/releases",
        "install": L("Download the single file PresentMon-2.6.0-x64.exe (not the big .msi) and put it in VOLT's tools folder. "
                     "CapFrameX also ships it, so having CapFrameX installed is enough.",
                     "Baixe o arquivo único PresentMon-2.6.0-x64.exe (não o .msi grande) e coloque na pasta tools do VOLT. "
                     "O CapFrameX já traz ele junto, então ter o CapFrameX instalado também serve."),
        "anticheat": L("Safe on technical grounds: it only reads Windows ETW events in its own process, no driver, no injection. "
                       "No anti-cheat has published a statement about it.",
                       "Seguro por motivos técnicos: só lê eventos ETW do Windows no próprio processo, sem driver e sem injeção. "
                       "Nenhum anti-cheat publicou posição sobre ele."),
        "names": r"(?i)^presentmon(?:[-_ ]?\d+(?:\.\d+)*)?(?:[-_ ]?(?:x64|x86|arm64))?\.exe$",
        "detect": [r"%ProgramFiles%\CapFrameX\PresentMon\PresentMon*.exe",
                   r"%ProgramFiles(x86)%\CapFrameX\PresentMon\PresentMon*.exe",
                   r"%LOCALAPPDATA%\Microsoft\WinGet\Links\PresentMon*.exe",
                   r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Intel.PresentMon.Console*\PresentMon*.exe"],
        "which": ["PresentMon.exe", "PresentMon-2.6.0-x64.exe"],
        "required_for": ["bench_capture", "lab_ab:game"],
        "launch": False,
    },
    {
        "id": "capframex", "name": "CapFrameX", "kind": "app",
        "purpose": L("Frametime capture and analysis app with charts (uses PresentMon inside).",
                     "App de captura e análise de frametimes com gráficos (usa o PresentMon por dentro)."),
        "uses": L("VOLT imports its captures from Documents\\CapFrameX\\Captures and can use its bundled PresentMon.",
                  "O VOLT importa as capturas de Documentos\\CapFrameX\\Captures e pode usar o PresentMon que vem com ele."),
        "url": "https://github.com/CXWorld/CapFrameX/releases",
        "page": "https://github.com/CXWorld/CapFrameX",
        "install": L("Install from the official releases page. Optional.", "Instale pela página oficial de releases. Opcional."),
        "anticheat": L("Capture is PresentMon (safe). Its overlay goes through RTSS, which hooks games: keep the overlay off in "
                       "anti-cheat games.",
                       "A captura é o PresentMon (seguro). O overlay passa pelo RTSS, que se injeta no jogo: deixe o overlay "
                       "desligado em jogos com anti-cheat."),
        "names": r"(?i)^capframex\.exe$",
        "detect": [r"%ProgramFiles%\CapFrameX\CapFrameX.exe", r"%ProgramFiles(x86)%\CapFrameX\CapFrameX.exe"],
        "which": [],
        "required_for": ["bench_import"],
        "launch": True,
    },
    {
        "id": "lhm", "name": "LibreHardwareMonitor", "kind": "app",
        "purpose": L("Reads CPU temperature and package power, which Windows does not expose on this laptop.",
                     "Lê temperatura e potência do pacote da CPU, que o Windows não mostra neste notebook."),
        "uses": L("Extra sensors during stress and Tune Lab, through its web server (Options > Remote Web Server > Run, port 8085).",
                  "Sensores extras no stress e no Tune Lab, pelo servidor web dele (Options > Remote Web Server > Run, porta 8085)."),
        "url": "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases",
        "page": "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor",
        "install": L("Optional. Use version 0.9.6 or newer (never 0.9.4 or older: they load the WinRing0 driver that Defender "
                     "flags). Unzip into VOLT's tools folder.",
                     "Opcional. Use a versão 0.9.6 ou mais nova (nunca 0.9.4 ou anterior: carregam o driver WinRing0, que o "
                     "Defender acusa). Descompacte na pasta tools do VOLT."),
        "anticheat": L("Optional: close it (or disable its driver) before FACEIT or Vanguard. Version 0.9.5+ loads the PawnIO "
                       "driver and FACEIT blocks PawnIO.sys. VOLT works without it.",
                       "Opcional: feche (ou desative o driver dele) antes de FACEIT ou Vanguard. A versão 0.9.5+ carrega o driver "
                       "PawnIO e o FACEIT bloqueia o PawnIO.sys. O VOLT funciona sem ele."),
        "names": r"(?i)^librehardwaremonitor\.exe$",
        "detect": [r"%ProgramFiles%\LibreHardwareMonitor\LibreHardwareMonitor.exe"],
        "which": [],
        "required_for": ["sensors:cpu_temp", "sensors:cpu_power"],
        "launch": True,
    },
    {
        "id": "diskspd", "name": "DiskSpd (Microsoft)", "kind": "cli",
        "purpose": L("Microsoft's disk benchmark engine (the same one CrystalDiskMark runs), bypasses the Windows cache.",
                     "Motor de teste de disco da Microsoft (o mesmo que o CrystalDiskMark usa), ignora o cache do Windows."),
        "uses": L("Disk part of the quick test. Without it VOLT uses its own unbuffered read, which is close but simpler.",
                  "Parte de disco do teste rápido. Sem ele o VOLT usa a própria leitura sem cache, parecida mas mais simples."),
        "url": "https://github.com/microsoft/diskspd/releases",
        "page": "https://github.com/microsoft/diskspd",
        "install": L("Download the zip, copy amd64\\diskspd.exe into VOLT's tools folder.",
                     "Baixe o zip e copie amd64\\diskspd.exe para a pasta tools do VOLT."),
        "anticheat": L("No driver, plain file I/O. Safe.", "Sem driver, só leitura e escrita de arquivo. Seguro."),
        "names": r"(?i)^diskspd\.exe$",
        "detect": [],
        "which": ["diskspd.exe"],
        "required_for": ["bench_synthetic:disk"],
        "launch": False,
    },
    {
        "id": "nvidia_app", "name": "NVIDIA App", "kind": "app",
        "purpose": L("NVIDIA's official app: driver updates and per-game graphics settings (replaced the old Control Panel).",
                     "App oficial da NVIDIA: atualização do driver e configurações gráficas por jogo (substituiu o antigo Painel de Controle)."),
        "uses": L("Driver update guide (your driver is below NVIDIA's security floor) and the per-game baseline.",
                  "Guia de atualização do driver (o seu está abaixo do mínimo de segurança da NVIDIA) e base por jogo."),
        "url": "https://www.nvidia.com/en-us/software/nvidia-app/",
        "page": "https://www.nvidia.com/en-us/software/nvidia-app/",
        "install": L("Install from NVIDIA's site. Turn off its overlay and instant replay if you do not use them.",
                     "Instale pelo site da NVIDIA. Desligue o overlay e o replay instantâneo se não usar."),
        "anticheat": L("Official NVIDIA software, safe. Its overlay can be turned off.",
                       "Software oficial da NVIDIA, seguro. O overlay pode ser desligado."),
        "names": r"(?i)^nvidia app\.exe$",
        "detect": [r"%ProgramFiles%\NVIDIA Corporation\NVIDIA App\CEF\NVIDIA App.exe",
                   r"%ProgramFiles%\NVIDIA Corporation\NVIDIA App\NVIDIA App.exe"],
        "which": [],
        "required_for": ["guide:nvidia_driver"],
        "launch": True,
    },
    {
        "id": "nvpi", "name": "NVIDIA Profile Inspector", "kind": "app",
        "purpose": L("Edits NVIDIA driver profiles directly (settings the NVIDIA App does not show). Optional, for advanced use.",
                     "Edita os perfis do driver NVIDIA direto (opções que o NVIDIA App não mostra). Opcional, uso avançado."),
        "uses": L("Only for guided steps; VOLT does not change driver profiles by itself.",
                  "Só para passos guiados; o VOLT não muda perfis do driver sozinho."),
        "url": "https://github.com/Orbmu2k/nvidiaProfileInspector/releases",
        "page": "https://github.com/Orbmu2k/nvidiaProfileInspector",
        "install": L("Unzip into VOLT's tools folder. Change settings with the game closed.",
                     "Descompacte na pasta tools do VOLT. Mude as opções com o jogo fechado."),
        "anticheat": L("Safe on technical grounds: it writes driver profiles through NVIDIA's NVAPI, no driver of its own, nothing "
                       "touches the game. No anti-cheat has published a statement about it.",
                       "Seguro por motivos técnicos: grava perfis do driver pela NVAPI da NVIDIA, sem driver próprio e sem mexer "
                       "no jogo. Nenhum anti-cheat publicou posição sobre ele."),
        "names": r"(?i)^nvidiaprofileinspector\.exe$",
        "detect": [],
        "which": [],
        "required_for": [],
        "launch": True,
    },
    {
        "id": "ddu", "name": "Display Driver Uninstaller (DDU)", "kind": "app",
        "purpose": L("Removes a graphics driver completely. Only needed if a normal driver update goes wrong.",
                     "Remove o driver de vídeo por completo. Só precisa se uma atualização normal der problema."),
        "uses": L("Driver update guide, fallback step only.", "Guia de atualização do driver, só como plano B."),
        "url": "https://www.wagnardsoft.com/display-driver-uninstaller-ddu",
        "page": "https://www.wagnardsoft.com/",
        "install": L("Download from Wagnardsoft, run in Safe Mode as its guide says. Not for routine use.",
                     "Baixe na Wagnardsoft e rode no Modo de Segurança como o guia dele explica. Não é para uso rotineiro."),
        "anticheat": L("Not related to anti-cheat (runs with games closed).",
                       "Não tem relação com anti-cheat (roda com os jogos fechados)."),
        "names": r"(?i)^display driver uninstaller\.exe$",
        "detect": [],
        "which": [],
        "required_for": ["guide:nvidia_driver"],
        "launch": True,
    },
    {
        "id": "latencymon", "name": "LatencyMon", "kind": "app",
        "purpose": L("Second opinion on DPC/ISR latency (drivers that stall the system and cause audio pops or micro stutter).",
                     "Segunda opinião sobre latência DPC/ISR (drivers que travam o sistema e causam estalos no áudio ou micro travadas)."),
        "uses": L("Optional check next to VOLT's own DPC/ISR reading.",
                  "Verificação opcional ao lado da leitura de DPC/ISR do próprio VOLT."),
        "url": "https://www.resplendence.com/latencymon",
        "page": "https://www.resplendence.com/latencymon_using",
        "install": L("Install the free Home edition. Run it with games closed for at least 5 minutes.",
                     "Instale a edição Home gratuita. Rode com os jogos fechados por pelo menos 5 minutos."),
        "anticheat": L("Uses its own kernel driver for in-depth tests: run it with games closed, never during anti-cheat sessions.",
                       "Usa driver de kernel próprio nos testes profundos: rode com os jogos fechados, nunca durante sessões com anti-cheat."),
        "names": r"(?i)^latmon\.exe$",
        "detect": [r"%ProgramFiles%\LatencyMon\LatMon.exe", r"%ProgramFiles(x86)%\LatencyMon\LatMon.exe"],
        "which": [],
        "required_for": [],
        "launch": True,
    },
    {
        "id": "hwinfo", "name": "HWiNFO64", "kind": "app",
        "purpose": L("Detailed sensor reader (temperatures, power, clocks, limits).",
                     "Leitor detalhado de sensores (temperaturas, potência, clocks, limites)."),
        "uses": L("Optional sensor source through its Shared Memory (the free version turns it off after 12 hours).",
                  "Fonte opcional de sensores pela Shared Memory dele (a versão gratuita desliga isso depois de 12 horas)."),
        "url": "https://www.hwinfo.com/download/",
        "page": "https://www.hwinfo.com/",
        "install": L("Install or use the portable zip. Optional.", "Instale ou use o zip portátil. Opcional."),
        "anticheat": L("Loads its own driver: close it before FACEIT or Vanguard sessions. VOLT works without it.",
                       "Carrega driver próprio: feche antes de sessões com FACEIT ou Vanguard. O VOLT funciona sem ele."),
        "names": r"(?i)^hwinfo64\.exe$",
        "detect": [r"%ProgramFiles%\HWiNFO64\HWiNFO64.exe"],
        "which": [],
        "required_for": [],
        "launch": True,
    },
    {
        "id": "waveform", "name": "Waveform bufferbloat test", "kind": "web",
        "purpose": L("Web test of how much your internet latency rises when the connection is busy (bufferbloat).",
                     "Teste na web de quanto a latência da sua internet sobe quando a conexão está ocupada (bufferbloat)."),
        "uses": L("Cross-check of VOLT's own network test (same A to F grade idea).",
                  "Conferência do teste de rede do próprio VOLT (mesma ideia de nota de A a F)."),
        "url": "https://www.waveform.com/tools/bufferbloat",
        "page": "https://www.waveform.com/tools/bufferbloat",
        "install": L("Nothing to install, it runs in the browser.", "Nada para instalar, roda no navegador."),
        "anticheat": L("Web page, no relation to anti-cheat.", "Página web, sem relação com anti-cheat."),
        "names": None, "detect": [], "which": [], "required_for": ["net_test:cross_check"], "launch": False,
    },
    {
        "id": "hp_support", "name": "HP support (BIOS and drivers)", "kind": "web",
        "purpose": L("Official HP page for your OMEN 16-wd0xxx: BIOS updates (F.27 is newer than your F.26) and HP drivers.",
                     "Página oficial da HP para o seu OMEN 16-wd0xxx: atualizações de BIOS (a F.27 é mais nova que a sua F.26) e drivers HP."),
        "uses": L("BIOS guide. VOLT never flashes a BIOS; it only checks the version after you update.",
                  "Guia de BIOS. O VOLT nunca grava BIOS; só confere a versão depois que você atualizar."),
        "url": "https://support.hp.com/br-pt/drivers",
        "page": "https://ftp.ext.hp.com/pub/pcbios/8BA9/8BA9.xml",
        "install": L("Search for 'OMEN 16-wd0' or use the serial number. Update the BIOS on AC power.",
                     "Pesquise por 'OMEN 16-wd0' ou use o número de série. Atualize a BIOS ligado na tomada."),
        "anticheat": L("Official HP page.", "Página oficial da HP."),
        "names": None, "detect": [], "which": [], "required_for": ["guide:bios"], "launch": False,
    },
]

_TOOLS_CACHE = {"t": 0.0, "data": None}
_TOOLS_LOCK = threading.Lock()


def tools_get(tool_id):
    for t in TOOLS_REGISTRY:
        if t["id"] == tool_id:
            return t
    return None


def tools_documents_dir():
    """The user's Documents folder, honoring a OneDrive redirect (User Shell Folders\\Personal)."""
    cand = []
    if IS_WIN and winreg is not None:
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                               r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
            try:
                val, _typ = winreg.QueryValueEx(k, "Personal")
                cand.append(os.path.expandvars(str(val)))
            finally:
                winreg.CloseKey(k)
        except OSError:
            pass
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    cand.append(os.path.join(home, "Documents"))
    od = os.environ.get("OneDrive")
    if od:
        cand.append(os.path.join(od, "Documents"))
    for c in cand:
        if c and os.path.isdir(c):
            return os.path.abspath(c)
    return os.path.abspath(cand[0]) if cand else None


def tools_capframex_dirs():
    """Folders where CapFrameX keeps captures: Documents\\CapFrameX(\\Captures) plus a custom absolute capture root
    from %APPDATA%\\CapFrameX\\Configuration\\AppSettings.json when it exists."""
    out = []
    docs = tools_documents_dir()
    if docs:
        out.append(os.path.join(docs, "CapFrameX"))
    cfg = os.path.join(os.environ.get("APPDATA", ""), "CapFrameX", "Configuration", "AppSettings.json")
    try:
        with open(cfg, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        for key in ("CaptureRootDirectory", "ObservedDirectory"):
            p = str(data.get(key) or "")
            if p and os.path.isabs(p) and os.path.isdir(p):
                p = os.path.abspath(p)
                drive, rest = os.path.splitdrive(p)
                if rest.strip("\\/"):          # never a drive root
                    out.append(p)
    except (OSError, ValueError, AttributeError):
        pass
    seen, res = set(), []
    for p in out:
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen:
            seen.add(k)
            res.append(os.path.abspath(p))
    return res


def tools_file_version(path):
    """File version from the PE version resource (Windows), else None."""
    if not IS_WIN or not path:
        return None
    try:
        ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
        ver.GetFileVersionInfoSizeW.restype = ctypes.c_uint32
        ver.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        ver.GetFileVersionInfoW.restype = ctypes.c_int
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(ctypes.c_uint32)]
        ver.VerQueryValueW.restype = ctypes.c_int
        dummy = ctypes.c_uint32(0)
        size = ver.GetFileVersionInfoSizeW(path, ctypes.byref(dummy))
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        ln = ctypes.c_uint32(0)
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)) or not ptr.value or ln.value < 16:
            return None
        sig, _sv, ms, ls = struct.unpack_from("<IIII", ctypes.string_at(ptr.value, 16), 0)
        if sig != 0xFEEF04BD:
            return None
        return "%d.%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    except Exception:
        log("tools: file version failed for %s" % anonymize_path(path), level="debug")
        return None


def _tools_version_from_name(path):
    m = re.search(r"(\d+\.\d+(?:\.\d+){0,2})", os.path.basename(path or ""))
    return m.group(1) if m else None


def _tools_version_key(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except (TypeError, ValueError):
        return (0,)


def _tools_walk(root, rx, max_depth=3):
    """Files under root (depth <= max_depth) whose basename matches rx."""
    out = []
    if not root or not os.path.isdir(root):
        return out
    root = os.path.abspath(root)
    base_depth = root.rstrip("\\/").count(os.sep)
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            if dirpath.rstrip("\\/").count(os.sep) - base_depth >= max_depth:
                dirnames[:] = []
            for fn in filenames:
                if rx.match(fn):
                    out.append(os.path.join(dirpath, fn))
            if len(out) > 50:
                break
    except OSError:
        pass
    return out


def _tools_detect_one(t):
    """All candidate paths for one tool, best first."""
    if not t.get("names"):
        return []
    rx = re.compile(t["names"])
    cands = []
    cands += _tools_walk(TOOLS_DIR, rx, 3)
    if IS_WIN:
        for pat in t.get("detect") or []:
            ex = os.path.expandvars(pat)
            if "%" in ex:
                continue                       # unset variable
            try:
                for p in glob.glob(ex):
                    if rx.match(os.path.basename(p)):
                        cands.append(p)
            except Exception:
                pass
        for name in t.get("which") or []:
            p = shutil.which(name)
            if p:
                cands.append(p)
    res, seen = [], set()
    for p in cands:
        try:
            ap = os.path.abspath(p)
        except Exception:
            continue
        k = os.path.normcase(ap)
        if k in seen or not os.path.isfile(ap):
            continue
        low = os.path.basename(ap).lower()
        if "service" in low or "uninstall" in low:
            continue
        seen.add(k)
        res.append(ap)
    if t["id"] == "presentmon":
        res.sort(key=lambda p: _tools_version_key(_tools_version_from_name(p) or tools_file_version(p) or "0"),
                 reverse=True)
    return res


def tools_status(force=False):
    """[{id, name, kind, purpose, uses, found, path, version, url, page, required_for, note, anticheat, install, launchable}]"""
    with _TOOLS_LOCK:
        if not force and _TOOLS_CACHE["data"] is not None and time.time() - _TOOLS_CACHE["t"] < 30:
            return copy.deepcopy(_TOOLS_CACHE["data"])
    out = []
    lhm_live = None
    for t in TOOLS_REGISTRY:
        row = {"id": t["id"], "name": t["name"], "kind": t["kind"], "purpose": t["purpose"], "uses": t["uses"],
               "url": t["url"], "page": t["page"], "install": t["install"], "anticheat": t["anticheat"],
               "note": t["anticheat"], "required_for": list(t["required_for"]), "found": False, "path": None,
               "version": None, "launchable": False}
        if t["kind"] == "web":
            row["found"] = None                 # nothing to install
            out.append(row)
            continue
        try:
            paths = _tools_detect_one(t)
        except Exception:
            log_exc("tools: detect %s" % t["id"])
            paths = []
        if paths:
            p = paths[0]
            row.update(found=True, path=p, version=_tools_version_from_name(p) if t["id"] == "presentmon" else None)
            if not row["version"]:
                row["version"] = tools_file_version(p)
            row["launchable"] = bool(t.get("launch"))
            if len(paths) > 1:
                row["others"] = paths[1:4]
            if t["id"] == "presentmon" and row["version"] and _tools_version_key(row["version"]) < (2, 0):
                row["note"] = L("PresentMon 1.x found: it works, but 2.6.0 is recommended. ",
                                "PresentMon 1.x encontrado: funciona, mas a 2.6.0 é a recomendada. ")
                row["note"] = {"en": row["note"]["en"] + t["anticheat"]["en"], "pt": row["note"]["pt"] + t["anticheat"]["pt"]}
        if t["id"] == "lhm":
            if lhm_live is None:
                try:
                    lhm_live = bool(lhm_read())
                except Exception:
                    lhm_live = False
            row["running"] = lhm_live
        out.append(row)
    with _TOOLS_LOCK:
        _TOOLS_CACHE["t"] = time.time()
        _TOOLS_CACHE["data"] = out
    return copy.deepcopy(out)


def tools_find(tool_id):
    """Absolute path of a detected tool, or None (web tools always None)."""
    for row in tools_status():
        if row["id"] == tool_id:
            return row["path"] if row["found"] else None
    return None


def tools_version(tool_id):
    for row in tools_status():
        if row["id"] == tool_id:
            return row.get("version")
    return None


def tools_summary():
    st = tools_status()
    found = [r["id"] for r in st if r["found"]]
    missing = [r["id"] for r in st if r["found"] is False]
    return {"found": found, "missing": missing, "tools_dir": TOOLS_DIR}


def tools_launch(tool_id):
    t = tools_get(tool_id)
    if not t:
        raise ApiError(404, L("Unknown tool.", "Ferramenta desconhecida."))
    if t["kind"] == "web":
        return {"ok": True, "open_url": t["url"], "message": L("Opening the page in your browser.", "Abrindo a página no navegador.")}
    if not t.get("launch"):
        raise ApiError(400, L("VOLT runs this tool by itself when needed; there is nothing to open.",
                              "O VOLT roda esta ferramenta sozinho quando precisa; não há o que abrir."))
    path = tools_find(tool_id)
    if not path:
        raise ApiError(404, Lf(L("%s was not found. Download link: ", "%s não foi encontrado. Link para baixar: "), t["name"]),
                       detail=t["url"])
    if not (os.path.isabs(path) and os.path.isfile(path) and path.lower().endswith(".exe")):
        raise ApiError(400, L("Refused: unexpected tool path.", "Recusado: caminho de ferramenta inesperado."))
    if DEMO or not IS_WIN:
        log("tools: launch %s (simulated)" % tool_id)
        return {"ok": True, "simulated": True, "path": path}
    try:
        subprocess.Popen([path], cwd=os.path.dirname(path), close_fds=True)
        log("tools: launched %s" % tool_id, path=anonymize_path(path))
        return {"ok": True, "path": path}
    except Exception as e:
        log_exc("tools: launch %s" % tool_id)
        raise ApiError(500, Lf(L("Could not open %s.", "Não consegui abrir %s."), t["name"]), detail=str(e))


@route("GET", "/api/tools")
def tools_api_list(req):
    force = str((req.query or {}).get("refresh", "")) in ("1", "true")
    return {"tools": tools_status(force=force), "tools_dir": TOOLS_DIR}


@route("POST", "/api/tools/launch")
def tools_api_launch(req):
    tid = str((req.body or {}).get("id") or "")
    return tools_launch(tid)

