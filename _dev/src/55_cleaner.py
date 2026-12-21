# ===========================================================================
# MODULE 55_cleaner.py
# ===========================================================================
# ---------------------------------------------------------------------------
# 55_cleaner  [B5]
# Junk cleaner, disk analyzer and the startup / services / programs / games managers.
#
# Safety model (R5 section 2, DECISIONS 5):
#   * nothing is deleted before ANALYZE listed it; clean_run deletes only manifest entries whose size and
#     modification time still match (re-walks, and says so, when the analysis is older than 30 minutes)
#   * Recycle Bin, crash dumps / WER, pip and conda caches are OFF by default; the Recycle Bin is flagged
#     irreversible; dumps are evidence for crash diagnosis
#   * a cleaning root that is (or sits below) a junction / symlink is refused; the walker never follows links
#   * user data folders (Known Folders, OneDrive, Dropbox, Google Drive), his code folders (.spyder-py3, "spyder"),
#     Python envs and VOLT itself are off limits at any depth
#   * app caches are cleaned only when that app is closed (per browser for cookies / history)
#   * clean_log records an honest status per item: admin_skipped / app_running / refused are NOT "cleaned"
#   * startup, service and GPU-preference changes go through B2's journal (journal_apply_op, same item ids as the
#     catalog's dynamic items: "startup:<hash>", "svc:<name>", "game_gpu_pref:<hash>"), so every change is
#     write-ahead journaled, read back, and undoable from the journal / RESTAURAR_TUDO; uninstalls use B1's
#     uninstall_program / remove_appx (opaque ids only) and are logged as irreversible
# ---------------------------------------------------------------------------

CLEAN_LOG_FILE = os.path.join(DATA_DIR, "clean_log.json")
CLEAN_UNINSTALL_LOG = os.path.join(DATA_DIR, "uninstall_log.json")
CLEAN_MANIFEST_TTL_S = 1800
CLEAN_MANIFEST_MAX = 400000
_CLEAN_STATE = {"analysis": None, "manifest": {}, "disk_ids": {}, "disk_last": None}
_CLEAN_LOCK = threading.RLock()
_CLEAN_REPARSE = 0x400

CLEAN_GROUPS = ["windows", "browsers", "apps", "gpu", "dev", "evidence"]
CLEAN_GROUP_NAMES = {
    "windows": L("Windows", "Windows"),
    "browsers": L("Browsers", "Navegadores"),
    "apps": L("Apps", "Aplicativos"),
    "gpu": L("Graphics", "Gráficos"),
    "dev": L("Python and dev tools", "Python e ferramentas de dev"),
    "evidence": L("Evidence and system", "Evidências e sistema"),
}
CLEAN_CHROMIUM = {
    "chrome": (r"%LOCALAPPDATA%\Google\Chrome\User Data", "chrome.exe"),
    "edge": (r"%LOCALAPPDATA%\Microsoft\Edge\User Data", "msedge.exe"),
    "brave": (r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data", "brave.exe"),
}
CLEAN_OPERA = {"opera": ("Opera Stable", "opera.exe"), "operagx": ("Opera GX Stable", "opera.exe")}
CLEAN_CODE_PARTS = (".spyder-py3", "spyder", "spyder-py3", "site-packages", ".git", ".venv", "venv", "envs")
_CLEAN_CODE_RX = re.compile(r"^(voltenv\d*|\.spyder.*)$", re.I)


def _clean_x(p):
    return os.path.normpath(os.path.expandvars(p))


def _clean_t(root, pattern="*", recursive=True, proc=None):
    """One cleaning target: (root folder, file name pattern, recursive, process that must be closed or None)."""
    return (_clean_x(root), pattern, recursive, proc)


def _clean_canon(p):
    try:
        p = os.path.realpath(os.path.abspath(p))
    except (OSError, ValueError):
        p = os.path.abspath(p)
    return os.path.normcase(os.path.normpath(p))


def _clean_under(path, folder):
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def _clean_home():
    h = os.environ.get("USERPROFILE") if IS_WIN else None
    return h or os.path.expanduser("~")


def _clean_known_folders():
    """Real locations of the user's data folders, including ones moved to another drive (Shell Folders key)."""
    out = []
    if IS_WIN and winreg is not None:
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders")
            try:
                i = 0
                while True:
                    try:
                        name, val, _t = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    if name.lower() in ("personal", "desktop", "my pictures", "my music", "my video", "favorites",
                                        "{374de290-123f-4565-9164-39c4925e467b}", "{4c5c32ff-bb9d-43b0-b5b4-2d72e54eaaa4}"):
                        if isinstance(val, str) and val:
                            out.append(val)
            finally:
                winreg.CloseKey(k)
        except OSError:
            pass
    return out


def _clean_protected_roots():
    """(system_folders, data_folders). A cleaning root may live INSIDE a system folder (caches do) but may never be
    one or contain one. Data folders are off limits at any depth."""
    system, data = set(), set()
    for p in ("%SystemDrive%\\", "%SystemRoot%", r"%SystemRoot%\System32", "%USERPROFILE%", "%APPDATA%",
              "%LOCALAPPDATA%", "%PROGRAMDATA%", "%ProgramFiles%", "%ProgramFiles(x86)%", "%PUBLIC%",
              r"%SystemDrive%\Users"):
        x = os.path.expandvars(p)
        if "%" not in x:
            system.add(_clean_canon(x))
    home = _clean_home()
    system.add(_clean_canon(home))
    for sub in ("Documents", "Desktop", "Downloads", "Pictures", "Videos", "Music", "Saved Games", "Favorites",
                "Contacts", "Links", "Searches", "3D Objects", "Dropbox", "Google Drive", "My Drive", "iCloudDrive",
                ".spyder-py3", "spyder", "voltenv", "voltenv2", ".ssh", ".conda\\envs", "anaconda3\\envs",
                "miniconda3\\envs", "source", "repos", "Projects", "projetos", "codigo", "code"):
        data.add(_clean_canon(os.path.join(home, sub)))
    try:
        for n in os.listdir(home):
            if n.lower().startswith(("onedrive", "dropbox", "google drive")):
                data.add(_clean_canon(os.path.join(home, n)))
    except OSError:
        pass
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        x = os.environ.get(var)
        if x:
            data.add(_clean_canon(x))
    for x in _clean_known_folders():
        data.add(_clean_canon(x))
    data.add(_clean_canon(BASE_DIR))
    data.add(_clean_canon(DATA_DIR))
    return system, data


def _clean_is_link_path(p):
    """True when p itself is a symlink / junction / mount point (FILE_ATTRIBUTE_REPARSE_POINT)."""
    try:
        if os.path.islink(p):
            return True
        st = os.lstat(p)
        return bool(getattr(st, "st_file_attributes", 0) & _CLEAN_REPARSE)
    except OSError:
        return False


def _clean_link_in_chain(root):
    """First component of root (root itself or any parent below the drive) that is a link, or None.
    A cache folder redirected with mklink /J to another place must not be emptied (R5 2.2)."""
    p = os.path.abspath(root)
    seen = 0
    while True:
        parent = os.path.dirname(p)
        if not parent or parent == p:
            return None
        if os.path.lexists(p) and _clean_is_link_path(p):
            return p
        p = parent
        seen += 1
        if seen > 64:
            return None


def _clean_has_code_part(path):
    parts = [x.lower() for x in re.split(r"[\\/]+", path) if x]
    return any(x in CLEAN_CODE_PARTS or _CLEAN_CODE_RX.match(x) for x in parts)


def clean_root_check(root, pattern="*", recursive=True):
    """(ok, reason). reason in: ok, unexpanded, not_absolute, link_root, code_folder, protected_data,
    system_folder, drive_root. A single named file (MEMORY.DMP in the Windows folder) skips the folder rules."""
    if not root or "%" in root:
        return False, "unexpanded"
    if not os.path.isabs(root):
        return False, "not_absolute"
    if _clean_link_in_chain(root):
        return False, "link_root"
    if _clean_has_code_part(root):
        return False, "code_folder"
    r = _clean_canon(root)
    if _clean_has_code_part(r):
        return False, "code_folder"
    system, data = _clean_protected_roots()
    if any(_clean_under(r, d) or _clean_under(d, r) for d in data):
        return False, "protected_data"
    single = not recursive and not any(ch in pattern for ch in "*?[")
    if single:
        return True, "ok"
    if any(_clean_under(s, r) for s in system):
        return False, "system_folder"
    _drive, rest = os.path.splitdrive(r)
    if len([x for x in re.split(r"[\\/]", rest) if x]) < 1:
        return False, "drive_root"
    return True, "ok"


CLEAN_REFUSE_TEXT = {
    "unexpanded": L("folder variable not set on this PC", "variável de pasta não existe neste PC"),
    "not_absolute": L("not an absolute path", "caminho não absoluto"),
    "link_root": L("the folder is a link (junction) to another place; VOLT does not clean through links",
                   "a pasta é um atalho (junction) para outro lugar; o VOLT não limpa através de atalhos"),
    "code_folder": L("code or Python environment folder, never touched", "pasta de código ou ambiente Python, nunca mexida"),
    "protected_data": L("user data folder, never touched", "pasta de dados do usuário, nunca mexida"),
    "system_folder": L("system folder, never cleaned as a whole", "pasta do sistema, nunca limpa por inteiro"),
    "drive_root": L("drive root, never cleaned", "raiz do disco, nunca limpa"),
}


# ---- target builders --------------------------------------------------------------------------------------------

def _clean_temp_target():
    p = _clean_x("%TEMP%")
    if "%" in p or os.path.basename(p).lower() not in ("temp", "tmp"):
        log("cleaner: user_temp skipped, TEMP does not look like a temp folder", level="warn")
        return []
    return [_clean_t(p)]


def _clean_chromium_profiles(ud):
    try:
        names = os.listdir(ud)
    except OSError:
        return []
    return [os.path.join(ud, n) for n in names
            if (n == "Default" or n.startswith("Profile ") or n == "Guest Profile") and os.path.isdir(os.path.join(ud, n))]


def _clean_chromium_cache(key):
    ud_raw, proc = CLEAN_CHROMIUM[key]
    ud = _clean_x(ud_raw)
    out = []
    for p in _clean_chromium_profiles(ud):
        for sub in ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"):
            out.append(_clean_t(os.path.join(p, sub), proc=proc))
    for sub in ("ShaderCache", "GrShaderCache", "GraphiteDawnCache", r"Crashpad\reports"):
        out.append(_clean_t(os.path.join(ud, sub), proc=proc))
    return out


def _clean_opera_cache():
    out = []
    for folder, proc in CLEAN_OPERA.values():
        for base in (r"%LOCALAPPDATA%\Opera Software", r"%APPDATA%\Opera Software"):
            root = os.path.join(_clean_x(base), folder)
            for sub in ("Cache", "Code Cache", "GPUCache", "ShaderCache"):
                out.append(_clean_t(os.path.join(root, sub), proc=proc))
    return out


def _clean_firefox_profiles(kind):
    base = _clean_x(r"%LOCALAPPDATA%\Mozilla\Firefox\Profiles" if kind == "local" else r"%APPDATA%\Mozilla\Firefox\Profiles")
    try:
        return [os.path.join(base, n) for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))]
    except OSError:
        return []


def _clean_firefox_cache():
    out = []
    for p in _clean_firefox_profiles("local"):
        for sub in ("cache2", "startupCache", "thumbnails", "jumpListCache"):
            out.append(_clean_t(os.path.join(p, sub), proc="firefox.exe"))
    return out


def _clean_cookie_targets():
    """Per browser: each target carries its own process, so one open browser does not block the others."""
    out = []
    for ud_raw, proc in CLEAN_CHROMIUM.values():
        for p in _clean_chromium_profiles(_clean_x(ud_raw)):
            out.append(_clean_t(os.path.join(p, "Network"), "Cookies*", False, proc))
            out.append(_clean_t(p, "Cookies*", False, proc))
    for folder, proc in CLEAN_OPERA.values():
        root = os.path.join(_clean_x(r"%APPDATA%\Opera Software"), folder)
        out.append(_clean_t(os.path.join(root, "Network"), "Cookies*", False, proc))
        out.append(_clean_t(root, "Cookies*", False, proc))
    for p in _clean_firefox_profiles("roaming"):
        out.append(_clean_t(p, "cookies.sqlite*", False, "firefox.exe"))
    return out


def _clean_history_targets():
    """Chromium keeps history apart from bookmarks. Firefox keeps both in places.sqlite: not touched."""
    out = []
    for ud_raw, proc in CLEAN_CHROMIUM.values():
        for p in _clean_chromium_profiles(_clean_x(ud_raw)):
            for pat in ("History", "History-journal", "Visited Links", "Top Sites", "Top Sites-journal"):
                out.append(_clean_t(p, pat, False, proc))
    for folder, proc in CLEAN_OPERA.values():
        root = os.path.join(_clean_x(r"%APPDATA%\Opera Software"), folder)
        for pat in ("History", "History-journal", "Visited Links"):
            out.append(_clean_t(root, pat, False, proc))
    return out


def _clean_steam_root():
    if not IS_WIN or winreg is None:
        return None
    for hive, path, name in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                             (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        try:
            k = winreg.OpenKey(hive, path)
            try:
                v = winreg.QueryValueEx(k, name)[0]
            finally:
                winreg.CloseKey(k)
            if v and os.path.isdir(v):
                return os.path.normpath(v)
        except OSError:
            continue
    return None


def _clean_steam_web():
    out = [_clean_t(r"%LOCALAPPDATA%\Steam\htmlcache")]
    root = _clean_steam_root()
    if root:
        out += [_clean_t(os.path.join(root, "appcache", "httpcache")), _clean_t(os.path.join(root, "logs")),
                _clean_t(os.path.join(root, "dumps"))]
    return out


def _clean_steam_libraries():
    root = _clean_steam_root()
    if not root:
        return []
    libs = [root]
    try:
        with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "r", encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                if p.lower() not in [x.lower() for x in libs]:
                    libs.append(p)
    except OSError:
        pass
    return libs


def _clean_steam_shader():
    return [_clean_t(os.path.join(lib, "steamapps", "shadercache")) for lib in _clean_steam_libraries()]


def _clean_conda_pkg_dirs():
    """Conda package caches: tarballs only (= conda clean --tarballs). Extracted packages are never touched."""
    cands = []
    for base in (sys.prefix, getattr(sys, "base_prefix", ""), os.environ.get("CONDA_PREFIX", ""),
                 r"%USERPROFILE%\anaconda3", r"%USERPROFILE%\miniconda3", r"%LOCALAPPDATA%\anaconda3",
                 r"C:\ProgramData\anaconda3", r"C:\ProgramData\miniconda3"):
        if base:
            b = _clean_x(base)
            if os.path.isdir(os.path.join(b, "conda-meta")) or os.path.isdir(os.path.join(b, "pkgs")):
                cands.append(os.path.join(b, "pkgs"))
    cands.append(_clean_x(r"%USERPROFILE%\.conda\pkgs"))
    out, seen = [], set()
    for pk in cands:
        c = os.path.normcase(os.path.normpath(pk))
        if c in seen or not os.path.isdir(pk):
            continue
        seen.add(c)
        out.append(pk)
    return out


def _clean_conda_targets():
    out = []
    for pk in _clean_conda_pkg_dirs():
        out += [_clean_t(pk, "*.tar.bz2", False), _clean_t(pk, "*.conda", False)]
    return out


def _clean_pip_targets():
    """Only the download cache (http, http-v2). Wheels pip BUILT locally stay: rebuilding them may need a compiler."""
    base = _clean_x(r"%LOCALAPPDATA%\pip\Cache")
    return [_clean_t(os.path.join(base, sub)) for sub in ("http", "http-v2")]


def _clean_item(cid, group, default, name, desc, targets, **kw):
    item = {"id": cid, "group": group, "default": default, "name": name, "desc": desc, "targets": targets}
    item.update(kw)
    return item


_CL_BROWSER_DESC = L("Browser cache: pages and images saved to load faster. Rebuilt automatically. Cleaned only while "
                     "that browser is closed.",
                     "Cache do navegador: páginas e imagens guardadas para abrir mais rápido. É refeito sozinho. Só é "
                     "limpo com o navegador fechado.")
_CL_REBUILD_DESC = L("Shader cache. Deleting it makes the next game launches stutter while it is rebuilt. Only useful "
                     "after a driver problem.",
                     "Cache de shaders. Apagar faz os próximos jogos engasgarem enquanto ele é refeito. Só vale a pena "
                     "depois de problema de driver.")

CLEAN_ITEMS = [
    _clean_item("user_temp", "windows", True, L("Your temporary files", "Seus arquivos temporários"),
        L("Files programs left in %TEMP%. Only files older than 24 hours.",
          "Arquivos que programas deixaram no %TEMP%. Só os com mais de 24 horas."),
        _clean_temp_target, min_age_h=24),
    _clean_item("win_temp", "windows", True, L("Windows temporary files", "Temporários do Windows"),
        L("C:\\Windows\\Temp, files older than 24 hours.", "C:\\Windows\\Temp, arquivos com mais de 24 horas."),
        lambda: [_clean_t(r"%SystemRoot%\Temp")], admin=True, min_age_h=24),
    _clean_item("wu_cache", "windows", True, L("Windows Update downloads", "Downloads do Windows Update"),
        L("Update files already installed. VOLT pauses the update service while cleaning and skips it when a restart "
          "is pending.",
          "Arquivos de atualizações já instaladas. O VOLT pausa o serviço de atualização durante a limpeza e pula "
          "quando há reinício pendente."),
        lambda: [_clean_t(r"%SystemRoot%\SoftwareDistribution\Download")], admin=True, min_age_h=24, special="wu"),
    _clean_item("do_cache", "windows", True, L("Delivery Optimization cache", "Cache de Otimização de Entrega"),
        L("Update pieces shared between PCs. Cleared with the official Windows command.",
          "Pedaços de atualização compartilhados entre PCs. Limpo com o comando oficial do Windows."),
        lambda: [_clean_t(r"%SystemRoot%\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache")],
        admin=True, min_age_h=24, special="delivery_opt"),
    _clean_item("thumbs", "windows", False, L("Thumbnail cache", "Cache de miniaturas"),
        L("Explorer picture previews. Rebuilt when you open the folders again.",
          "Prévias de imagens do Explorer. São refeitas quando você abre as pastas de novo."),
        lambda: [_clean_t(r"%LOCALAPPDATA%\Microsoft\Windows\Explorer", "thumbcache_*.db", False)]),
    _clean_item("win_logs", "windows", False, L("Old Windows logs", "Logs antigos do Windows"),
        L("Setup and servicing logs older than 7 days.", "Logs de instalação e manutenção com mais de 7 dias."),
        lambda: [_clean_t(r"%SystemRoot%\Logs", "*.log"), _clean_t(r"%SystemRoot%\Logs", "*.etl")], admin=True, min_age_h=168),
    _clean_item("recycle_old", "windows", False, L("Recycle Bin: items deleted over 30 days ago", "Lixeira: itens apagados há mais de 30 dias"),
        L("Files YOU deleted more than 30 days ago (your user only). This CANNOT be undone.",
          "Arquivos que VOCÊ apagou há mais de 30 dias (só do seu usuário). NÃO dá para desfazer."),
        lambda: [], special="recycle_old", irreversible=True),
    _clean_item("recycle", "windows", False, L("Recycle Bin: empty everything", "Lixeira: esvaziar tudo"),
        L("Every file in the Recycle Bin, all drives. This CANNOT be undone. Tip: Storage Sense can do it "
          "automatically after 30 days.",
          "Todos os arquivos da Lixeira, em todos os discos. NÃO dá para desfazer. Dica: o Sensor de Armazenamento "
          "faz isso sozinho depois de 30 dias."),
        lambda: [], special="recycle", irreversible=True),
    _clean_item("chrome", "browsers", True, L("Chrome cache", "Cache do Chrome"), _CL_BROWSER_DESC,
        lambda: _clean_chromium_cache("chrome"), procs=["chrome.exe"]),
    _clean_item("edge", "browsers", True, L("Edge cache", "Cache do Edge"), _CL_BROWSER_DESC,
        lambda: _clean_chromium_cache("edge"), procs=["msedge.exe"]),
    _clean_item("brave", "browsers", True, L("Brave cache", "Cache do Brave"), _CL_BROWSER_DESC,
        lambda: _clean_chromium_cache("brave"), procs=["brave.exe"]),
    _clean_item("opera", "browsers", True, L("Opera / Opera GX cache", "Cache do Opera / Opera GX"), _CL_BROWSER_DESC,
        _clean_opera_cache, procs=["opera.exe"]),
    _clean_item("firefox", "browsers", True, L("Firefox cache", "Cache do Firefox"), _CL_BROWSER_DESC,
        _clean_firefox_cache, procs=["firefox.exe"]),
    _clean_item("cookies", "browsers", False, L("Cookies (signs you out of sites)", "Cookies (desloga dos sites)"),
        L("Logs you out of every website. Privacy only, no speed gain. Each browser is cleaned only while it is closed.",
          "Desloga você de todos os sites. Só privacidade, sem ganho de velocidade. Cada navegador só é limpo fechado."),
        _clean_cookie_targets, privacy=True, per_target_procs=True),
    _clean_item("history", "browsers", False, L("Browsing history", "Histórico de navegação"),
        L("Chromium browsers only (bookmarks are kept). Privacy only, no speed gain.",
          "Só navegadores Chromium (favoritos ficam). Só privacidade, sem ganho de velocidade."),
        _clean_history_targets, privacy=True, per_target_procs=True),
    _clean_item("discord", "apps", True, L("Discord cache", "Cache do Discord"),
        L("Images and code Discord saved. Rebuilt automatically. Only while Discord is closed.",
          "Imagens e código que o Discord guardou. É refeito sozinho. Só com o Discord fechado."),
        lambda: [_clean_t(r"%APPDATA%\discord\Cache"), _clean_t(r"%APPDATA%\discord\Code Cache"),
                 _clean_t(r"%APPDATA%\discord\GPUCache")], procs=["discord.exe"]),
    _clean_item("steam", "apps", True, L("Steam web cache and logs", "Cache web e logs da Steam"),
        L("Store pages, logs and crash dumps of the Steam client (not your games). Only while Steam is closed.",
          "Páginas da loja, logs e dumps do cliente Steam (não seus jogos). Só com a Steam fechada."),
        _clean_steam_web, procs=["steam.exe", "steamwebhelper.exe"]),
    _clean_item("epic", "apps", True, L("Epic launcher cache and logs", "Cache e logs do launcher da Epic"),
        L("Web cache and logs of the Epic launcher. Only while it is closed.",
          "Cache web e logs do launcher da Epic. Só com ele fechado."),
        lambda: [_clean_t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache"),
                 _clean_t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache_4147"),
                 _clean_t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache_4430"),
                 _clean_t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\Logs")], procs=["epicgameslauncher.exe"]),
    _clean_item("spotify", "apps", False, L("Spotify offline cache", "Cache offline do Spotify"),
        L("Songs Spotify cached; they download again when played.",
          "Músicas que o Spotify guardou; baixam de novo quando tocadas."),
        lambda: [_clean_t(r"%LOCALAPPDATA%\Spotify\Data")], procs=["spotify.exe"]),
    _clean_item("vscode", "apps", True, L("VS Code cache and logs", "Cache e logs do VS Code"),
        L("Editor caches and logs. Your code and settings are not touched. Only while VS Code is closed.",
          "Caches e logs do editor. Seu código e configurações não são tocados. Só com o VS Code fechado."),
        lambda: [_clean_t(os.path.join(r"%APPDATA%\Code", s)) for s in
                 ("Cache", "CachedData", "Code Cache", "GPUCache", "CachedExtensionVSIXs", "logs")], procs=["code.exe"]),
    _clean_item("nv_installer", "gpu", True, L("Old NVIDIA installer files", "Instaladores antigos da NVIDIA"),
        L("Extracted driver installers left on C:. Only files older than 24 hours (a download in progress is kept).",
          "Instaladores de driver extraídos que ficaram no C:. Só com mais de 24 horas (download em andamento fica)."),
        lambda: [_clean_t(r"%SystemDrive%\NVIDIA"), _clean_t(r"%PROGRAMDATA%\NVIDIA Corporation\Downloader")],
        admin=True, min_age_h=24),
    _clean_item("dx_cache", "gpu", False, L("DirectX shader cache", "Cache de shaders do DirectX"), _CL_REBUILD_DESC,
        lambda: [_clean_t(r"%LOCALAPPDATA%\D3DSCache")], rebuild=True),
    _clean_item("nv_cache", "gpu", False, L("NVIDIA shader cache", "Cache de shaders da NVIDIA"), _CL_REBUILD_DESC,
        lambda: [_clean_t(r"%LOCALAPPDATA%\NVIDIA\DXCache"), _clean_t(r"%LOCALAPPDATA%\NVIDIA\GLCache"),
                 _clean_t(r"%PROGRAMDATA%\NVIDIA Corporation\NV_Cache")], rebuild=True),
    _clean_item("steam_shader", "gpu", False, L("Steam shader pre-caches", "Pré-cache de shaders da Steam"), _CL_REBUILD_DESC,
        _clean_steam_shader, rebuild=True, procs=["steam.exe"]),
    _clean_item("pip", "dev", False, L("pip download cache", "Cache de downloads do pip"),
        L("Python packages pip downloaded (http cache only). Wheels pip built on this PC are kept, because rebuilding "
          "them can need a compiler. Opt in only.",
          "Pacotes Python que o pip baixou (só o cache http). Wheels que o pip compilou neste PC ficam, porque "
          "recompilar pode exigir compilador. Só se você marcar."),
        _clean_pip_targets),
    _clean_item("conda", "dev", False, L("conda package tarballs", "Pacotes compactados do conda"),
        L("Downloaded .conda / .tar.bz2 files in the pkgs folder (same as 'conda clean --tarballs'). Installed "
          "environments are not touched. Opt in only.",
          "Arquivos .conda / .tar.bz2 baixados na pasta pkgs (igual a 'conda clean --tarballs'). Ambientes "
          "instalados não são tocados. Só se você marcar."),
        _clean_conda_targets),
    _clean_item("npm", "dev", False, L("npm cache", "Cache do npm"),
        L("Node packages npm downloaded.", "Pacotes Node que o npm baixou."),
        lambda: [_clean_t(r"%LOCALAPPDATA%\npm-cache\_cacache")]),
    _clean_item("dumps", "evidence", False, L("Crash dumps", "Dumps de travamento"),
        L("Memory dumps from blue screens and app crashes. KEEP them while you are chasing a crash or blue screen: "
          "they are the evidence.",
          "Despejos de memória de telas azuis e apps que travaram. GUARDE enquanto estiver investigando travamento "
          "ou tela azul: eles são a prova."),
        lambda: [_clean_t(r"%SystemRoot%\Minidump", "*.dmp"), _clean_t(r"%SystemRoot%", "MEMORY.DMP", False),
                 _clean_t(r"%LOCALAPPDATA%\CrashDumps", "*.dmp")], admin=True, evidence=True),
    _clean_item("wer", "evidence", False, L("Windows error reports", "Relatórios de erro do Windows"),
        L("Crash reports Windows keeps. Small, and useful when diagnosing game crashes.",
          "Relatórios de travamento que o Windows guarda. Pequenos e úteis para diagnosticar jogos que travam."),
        lambda: [_clean_t(r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportArchive"),
                 _clean_t(r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportQueue"),
                 _clean_t(r"%LOCALAPPDATA%\Microsoft\Windows\WER")], evidence=True),
    _clean_item("lkr", "evidence", False, L("GPU / kernel live dumps (view only)", "Dumps ao vivo de GPU / kernel (só ver)"),
        L("C:\\Windows\\LiveKernelReports: written when the GPU driver resets (TDR). Shown as evidence, never deleted "
          "by VOLT.",
          "C:\\Windows\\LiveKernelReports: gravado quando o driver de vídeo reinicia (TDR). Mostrado como evidência, "
          "o VOLT nunca apaga."),
        lambda: [_clean_t(r"%SystemRoot%\LiveKernelReports")], inventory=True),
    _clean_item("windows_old", "evidence", False, L("Previous Windows installation (view only)", "Instalação anterior do Windows (só ver)"),
        L("C:\\Windows.old. Remove it in Settings > System > Storage > Temporary files > Previous Windows "
          "installation(s). VOLT only shows the size.",
          "C:\\Windows.old. Remova em Configurações > Sistema > Armazenamento > Arquivos temporários > Instalações "
          "anteriores do Windows. O VOLT só mostra o tamanho."),
        lambda: [_clean_t(r"%SystemDrive%\Windows.old")], inventory=True),
    _clean_item("dism", "evidence", False, L("Windows component store cleanup (DISM)", "Limpeza do repositório de componentes (DISM)"),
        L("Removes superseded Windows components with DISM /StartComponentCleanup. Never /ResetBase, so installed "
          "updates can still be uninstalled. Takes several minutes.",
          "Remove componentes do Windows substituídos com DISM /StartComponentCleanup. Nunca /ResetBase, então as "
          "atualizações instaladas continuam desinstaláveis. Leva alguns minutos."),
        lambda: [], admin=True, special="dism"),
]
CLEAN_BY_ID = dict((c["id"], c) for c in CLEAN_ITEMS)
CLEAN_DEFAULT_IDS = [c["id"] for c in CLEAN_ITEMS if c.get("default")]

# Demo sizes mirror his real 2026-09-30 analysis (fixtures/scan.json "junk"); recycle bin shows a refilled bin.
CLEAN_DEMO_JUNK = {
    "user_temp": (0.101, 226), "win_temp": (0.148, 206), "wu_cache": (0.231, 43), "do_cache": (0.0, 0),
    "thumbs": (0.16, 9), "win_logs": (0.34, 150), "recycle_old": (2.9, 41), "recycle": (6.2, 77),
    "chrome": (0.024, 274), "edge": (1.085, 8202), "brave": (0.0, 0), "opera": (0.0, 0), "firefox": (0.0, 0),
    "cookies": (0.004, 6), "history": (0.03, 8), "discord": (0.205, 2098), "steam": (0.791, 15437),
    "epic": (0.053, 334), "spotify": (0.0, 0), "vscode": (0.328, 593), "nv_installer": (0.177, 5),
    "dx_cache": (0.51, 96), "nv_cache": (0.33, 40), "steam_shader": (3.2, 540), "pip": (1.423, 1971),
    "conda": (1.616, 690), "npm": (0.0, 0), "dumps": (0.624, 10), "wer": (0.001, 28), "lkr": (0.31, 3),
    "windows_old": (0.0, 0), "dism": (1.9, 0),
}
CLEAN_DEMO_RUNNING = {"msedge.exe", "discord.exe", "steam.exe", "steamwebhelper.exe", "code.exe"}


# ---- walking and deleting -------------------------------------------------------------------------------------

def _clean_entry_is_link(entry):
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & _CLEAN_REPARSE)
    except OSError:
        return True


def _clean_age_s(st, now):
    born = getattr(st, "st_birthtime", None)
    if born is None:
        born = st.st_ctime if IS_WIN else st.st_mtime
    return now - max(st.st_mtime, born)


def _clean_long(path):
    if IS_WIN and len(path) >= 240 and not path.startswith("\\\\?\\"):
        ap = os.path.abspath(path)
        if ap.startswith("\\\\"):
            return "\\\\?\\UNC\\" + ap[2:]
        return "\\\\?\\" + ap
    return path


def _clean_walk(root, pattern, recursive, min_age_s=0, stop=None):
    """(path, size, mtime) of files under root matching pattern. Never follows links / junctions, never enters code
    folders or VOLT's own folders."""
    if not os.path.isdir(root):
        return
    now = time.time()
    pat = pattern.lower()
    skip = {_clean_canon(BASE_DIR), _clean_canon(DATA_DIR)}
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(_clean_long(d))
        except OSError:
            continue
        with it:
            for e in it:
                if stop is not None and stop():
                    return
                try:
                    if _clean_entry_is_link(e):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if not recursive:
                            continue
                        n = e.name.lower()
                        if n in CLEAN_CODE_PARTS or _CLEAN_CODE_RX.match(n):
                            continue
                        if os.path.normcase(os.path.normpath(e.path)) in skip:
                            continue
                        stack.append(e.path)
                        continue
                    if not fnmatch.fnmatch(e.name.lower(), pat):
                        continue
                    st = e.stat(follow_symlinks=False)
                    if min_age_s and _clean_age_s(st, now) < min_age_s:
                        continue
                    yield e.path, st.st_size, st.st_mtime
                except OSError:
                    continue


def _clean_delete(path, size=None, mtime=None):
    """'deleted' | 'changed' (file differs from the analysis) | 'failed' (in use / denied)."""
    p = _clean_long(path)
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return "deleted"
    except OSError:
        return "failed"
    if size is not None and (st.st_size != size or abs(st.st_mtime - (mtime or st.st_mtime)) > 2.0):
        return "changed"
    if getattr(st, "st_file_attributes", 0) & _CLEAN_REPARSE:
        return "changed"
    try:
        os.remove(p)
        return "deleted"
    except FileNotFoundError:
        return "deleted"
    except PermissionError:
        try:
            os.chmod(p, 0o666)
            os.remove(p)
            return "deleted"
        except OSError:
            return "failed"
    except OSError:
        return "failed"


def _clean_path_in_target(path, root, pattern, recursive):
    """The manifest path really belongs to this target: under root (directly when not recursive) and matching the
    pattern. Guards clean_run against a manifest entry that no longer fits the target it was listed for."""
    try:
        p = os.path.normcase(os.path.abspath(path))
        r = os.path.normcase(os.path.abspath(root))
    except (OSError, ValueError):
        return False
    if not _clean_under(p, r) or p == r:
        return False
    if not recursive and os.path.dirname(p) != r:
        return False
    return fnmatch.fnmatch(os.path.basename(p).lower(), (pattern or "*").lower())


def _clean_prunable(root, pattern, recursive):
    """Empty sub-folders are removed only inside folders VOLT cleans as a whole (recursive "*" caches). Never in a
    browser profile, the conda pkgs folder or Explorer's folder (pattern targets), never in C:\\Windows\\Logs
    (services expect their log folders)."""
    if not recursive or (pattern or "*") != "*":
        return False
    logs = os.path.expandvars(r"%SystemRoot%\Logs")
    if "%" not in logs and _clean_under(_clean_canon(root), _clean_canon(logs)):
        return False
    return True


def _clean_prune(root, min_age_s=0):
    """Removes folders left empty under root, deepest first. Never root, never through links, never young folders."""
    now = time.time()
    dirs, stack = [], [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(_clean_long(d)) as it:
                for e in it:
                    try:
                        if not _clean_entry_is_link(e) and e.is_dir(follow_symlinks=False):
                            dirs.append(e.path)
                            stack.append(e.path)
                    except OSError:
                        continue
        except OSError:
            continue
    for d in reversed(dirs):
        try:
            if min_age_s and _clean_age_s(os.stat(d), now) < min_age_s:
                continue
            if not os.listdir(d):
                os.rmdir(d)
        except OSError:
            continue


def _clean_running():
    if DEMO:
        return set(CLEAN_DEMO_RUNNING)
    names = set()
    try:
        for p in process_list(0) or []:
            n = (p.get("name") or "").lower()
            if n:
                names.add(n)
        return names
    except Exception:
        pass
    if HAVE_PSUTIL:
        try:
            for p in psutil.process_iter(["name"]):
                n = (p.info.get("name") or "").lower()
                if n:
                    names.add(n)
        except Exception:
            pass
    return names


def _clean_reboot_pending():
    """Strong pending-restart reasons only (Windows Update / CBS); PendingFileRenameOperations alone is ignored."""
    try:
        return [r for r in (reboot_pending() or []) if not isinstance(r, dict) or r.get("strong", True)]
    except Exception:
        return []


def _clean_is_admin():
    try:
        return bool(ADMIN)
    except NameError:
        return False


# ---- Recycle Bin -------------------------------------------------------------------------------------------------

class _CLEAN_RBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def clean_recycle_info():
    """(bytes, items) of the whole Recycle Bin (all drives)."""
    if DEMO or not IS_WIN:
        gb, n = CLEAN_DEMO_JUNK["recycle"]
        return (int(gb * 1024 ** 3), n) if DEMO else (0, 0)
    try:
        info = _CLEAN_RBINFO()
        info.cbSize = ctypes.sizeof(info)
        fn = ctypes.WinDLL("shell32").SHQueryRecycleBinW  # private instance (never the shared ctypes.windll)
        fn.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        fn.restype = ctypes.c_int32                       # HRESULT
        if fn(None, ctypes.byref(info)) == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except Exception:
        log_exc("recycle bin query")
    return 0, 0


def _clean_recycle_empty_all():
    if DRY_RUN:
        return True
    try:
        fn = ctypes.WinDLL("shell32").SHEmptyRecycleBinW
        fn.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
        fn.restype = ctypes.c_int32                       # HRESULT
        rc = fn(None, None, 0x1 | 0x2 | 0x4)
        return rc == 0 or clean_recycle_info()[0] == 0
    except Exception:
        log_exc("recycle bin empty")
        return False


def _clean_user_sid():
    if not IS_WIN:
        return None
    try:
        rc, out, _err = run([sys_exe("whoami.exe"), "/user", "/fo", "csv", "/nh"], timeout=10)
        m = re.search(r"\"(S-1-[0-9-]+)\"", out or "")
        return m.group(1) if m else None
    except Exception:
        log_exc("whoami /user")
        return None


def _clean_parse_recycle_i(data):
    """$I record -> (original size, deleted unix time, original path) or None. v1 (Vista-8) and v2 (Win10+)."""
    if len(data) < 28:
        return None
    ver, size, ft = struct.unpack_from("<qqq", data, 0)
    if ver == 2:
        n = struct.unpack_from("<i", data, 24)[0]
        if n < 0 or n > 32768:
            return None
        name = data[28:28 + 2 * n].decode("utf-16-le", "replace").rstrip("\x00")
    elif ver == 1:
        name = data[24:24 + 520].decode("utf-16-le", "replace").split("\x00")[0]
    else:
        return None
    deleted = ft / 1e7 - 11644473600.0 if ft > 0 else 0.0
    return size, deleted, name


def _clean_recycle_old_scan(days=30):
    """Items of the current user's Recycle Bin deleted more than `days` ago, on every drive."""
    if DEMO or not IS_WIN:
        if not DEMO:
            return []
        now = time.time()
        return [{"i_path": "", "r_path": "", "size": int(2.9 * 1024 ** 3 * w), "deleted": now - d * 86400,
                 "original": p} for w, d, p in ((0.62, 44, r"C:\Users\andre\Videos\clip_old_2026-08.mp4"),
                                                 (0.25, 61, r"C:\Users\andre\Downloads\Win11_25H2.iso"),
                                                 (0.13, 35, r"C:\Users\andre\Downloads\CS2_demos.zip"))]
    sid = _clean_user_sid()
    if not sid:
        return []
    cutoff = time.time() - days * 86400
    out = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        folder = "%s:\\$Recycle.Bin\\%s" % (letter, sid)
        if not os.path.isdir(folder):
            continue
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for n in names:
            if not n.upper().startswith("$I"):
                continue
            ip = os.path.join(folder, n)
            try:
                with open(ip, "rb") as f:
                    rec = _clean_parse_recycle_i(f.read(4096))
            except OSError:
                continue
            if not rec or rec[1] <= 0 or rec[1] > cutoff:
                continue
            out.append({"i_path": ip, "r_path": os.path.join(folder, "$R" + n[2:]), "size": rec[0],
                        "deleted": rec[1], "original": rec[2]})
    return out


def _clean_remove_tree(path):
    """Deletes a $R file or folder without following links (links inside are removed as links)."""
    if not os.path.lexists(path):
        return True
    if _clean_is_link_path(path):
        try:
            os.rmdir(path)
        except OSError:
            try:
                os.unlink(path)
            except OSError:
                return False
        return True
    if os.path.isfile(path):
        return _clean_delete(path) == "deleted"
    stack, dirs = [path], [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(_clean_long(d)) as it:
                for e in it:
                    if _clean_entry_is_link(e):
                        try:
                            os.rmdir(e.path)
                        except OSError:
                            try:
                                os.unlink(e.path)
                            except OSError:
                                pass
                    elif e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        dirs.append(e.path)
                    else:
                        _clean_delete(e.path)
        except OSError:
            continue
    for d in reversed(dirs):
        try:
            os.rmdir(_clean_long(d))
        except OSError:
            pass
    return not os.path.lexists(path)


# ---- DISM --------------------------------------------------------------------------------------------------------

def _clean_parse_size(text):
    m = re.match(r"\s*([\d.,]+)\s*(bytes|KB|MB|GB|TB)", text or "", re.I)
    if not m:
        return None
    v = safe_float(m.group(1), 0.0)
    mult = {"bytes": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3, "tb": 1024 ** 4}[m.group(2).lower()]
    return int(v * mult)


def clean_dism_analyze(job=None):
    """DISM /AnalyzeComponentStore /English -> {ok, recommended, backups_bytes, reclaimable_packages, raw}."""
    if DEMO or not IS_WIN:
        if not DEMO:
            return {"ok": False, "reason": "not_windows"}
        return {"ok": True, "recommended": True, "backups_bytes": int(1.9 * 1024 ** 3), "reclaimable_packages": 3,
                "estimate": True}
    if not _clean_is_admin():
        return {"ok": False, "reason": "admin"}
    try:
        rc, out, err = run([sys_exe("Dism.exe"), "/Online", "/Cleanup-Image", "/AnalyzeComponentStore", "/English"],
                           timeout=600)
    except Exception:
        log_exc("dism analyze")
        return {"ok": False, "reason": "error"}
    text = out or ""
    res = {"ok": rc == 0, "rc": rc, "raw": text[-600:], "estimate": True}
    m = re.search(r"Backups and Disabled Features\s*:\s*([^\r\n]+)", text)
    res["backups_bytes"] = _clean_parse_size(m.group(1)) if m else None
    m = re.search(r"Number of Reclaimable Packages\s*:\s*(\d+)", text)
    res["reclaimable_packages"] = int(m.group(1)) if m else None
    m = re.search(r"Component Store Cleanup Recommended\s*:\s*(\w+)", text)
    res["recommended"] = (m.group(1).lower() == "yes") if m else None
    return res


def clean_dism_run(job=None, timeout_s=3600):
    """DISM /StartComponentCleanup (no /ResetBase). DISM is never killed: on timeout VOLT stops waiting."""
    if DRY_RUN:
        time.sleep(0.2)
        return {"status": "simulated"}
    if not _clean_is_admin():
        return {"status": "admin_skipped"}
    if _clean_reboot_pending():
        return {"status": "reboot_pending"}
    out_path = os.path.join(PATHS["logs"], "dism_%s.txt" % ts_compact())
    try:
        # output goes to a file, never a pipe: DISM prints progress and would block on a full pipe nobody reads
        fout = open(out_path, "wb")
    except OSError as e:
        return {"status": "error", "detail": str(e)}
    try:
        p = subprocess.Popen([sys_exe("Dism.exe"), "/Online", "/Cleanup-Image", "/StartComponentCleanup", "/English"],
                             stdout=fout, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=CREATE_NO_WINDOW)
    except Exception as e:
        fout.close()
        log_exc("dism start")
        return {"status": "error", "detail": str(e)}
    t0 = time.time()
    try:
        while p.poll() is None:
            if time.time() - t0 > timeout_s or job_cancelled(job):
                log("dism still running after %d s; VOLT stopped waiting (not killed)" % int(time.time() - t0), level="warn")
                return {"status": "running_in_background", "log": anonymize_path(out_path)}
            job_progress(job, None, Lf(L("DISM running for %d s", "DISM rodando há %d s"), int(time.time() - t0)))
            time.sleep(2.0)
    finally:
        fout.close()
    try:
        with open(out_path, "rb") as f:
            out = f.read()[-4000:].decode("utf-8", "replace")
    except OSError:
        out = ""
    return {"status": "cleaned" if p.returncode == 0 else "error", "rc": p.returncode, "detail": out.strip()[-300:]}


# ---- analyze / run -----------------------------------------------------------------------------------------------

def _clean_item_public(item):
    return {"id": item["id"], "group": item["group"], "group_name": CLEAN_GROUP_NAMES.get(item["group"]),
            "name": item["name"], "desc": item["desc"], "default": bool(item.get("default")),
            "admin": bool(item.get("admin")), "irreversible": bool(item.get("irreversible")),
            "evidence": bool(item.get("evidence")), "inventory": bool(item.get("inventory")),
            "privacy": bool(item.get("privacy")), "rebuild": bool(item.get("rebuild")),
            "procs": list(item.get("procs", []))}


def clean_items():
    """Static list of cleaner items (defaults, flags, texts) for the UI."""
    return [_clean_item_public(c) for c in CLEAN_ITEMS]


def _clean_targets(item):
    """(allowed targets, refused [{root, reason}])."""
    ok, refused = [], []
    try:
        raw = item["targets"]() or []
    except Exception:
        log_exc("clean targets %s" % item["id"])
        raw = []
    for t in raw:
        root, pat, rec = t[0], t[1], t[2]
        good, why = clean_root_check(root, pat, rec)
        if good:
            ok.append(t)
        elif why != "unexpanded" or IS_WIN:
            refused.append({"root": root, "reason": why})
    return ok, refused


def _clean_status_text(status, extra=None):
    T = {
        "found": L("found", "encontrado"),
        "nothing": L("nothing to clean", "nada para limpar"),
        "cleaned": L("cleaned", "limpo"),
        "partial": L("partly cleaned (some files in use)", "limpo em parte (arquivos em uso)"),
        "failed": L("nothing could be deleted (files in use or access denied)",
                    "nada pôde ser apagado (arquivos em uso ou acesso negado)"),
        "admin_skipped": L("skipped: needs Administrator", "pulado: precisa de Administrador"),
        "app_running": L("skipped: close %s first", "pulado: feche %s antes"),
        "refused": L("skipped: safety guard refused the folder", "pulado: a proteção recusou a pasta"),
        "inventory_only": L("view only, VOLT never deletes this", "só visualização, o VOLT nunca apaga isto"),
        "reboot_pending": L("skipped: restart Windows first (an update is pending)",
                            "pulado: reinicie o Windows antes (atualização pendente)"),
        "simulated": L("simulated (demo / dry run, nothing deleted)", "simulado (demo / teste, nada apagado)"),
        "running_in_background": L("still running in the background", "ainda rodando em segundo plano"),
        "error": L("error, see log", "erro, veja o log"),
        "cancelled": L("cancelled", "cancelado"),
    }
    t = T.get(status, L(status))
    if status == "app_running":
        t = Lf(t, ", ".join(extra or []) or "?")
    return t


def clean_analyze(job, ids=None):
    """Read-only analysis. -> {when, items:[{...item, bytes, files, status, reason, running, admin_needed,
    refused, sample}], total_bytes, default_bytes, demo, dry}. Keeps a manifest for clean_run."""
    ids = [i for i in (ids or [c["id"] for c in CLEAN_ITEMS]) if i in CLEAN_BY_ID]
    running = _clean_running()
    admin = _clean_is_admin()
    out_items, manifest = [], {}
    stop = (lambda: job_cancelled(job)) if job else None
    total_entries = 0
    for n, cid in enumerate(ids):
        item = CLEAN_BY_ID[cid]
        job_progress(job, int(100.0 * n / max(1, len(ids))), Lf(L("Analyzing: %s", "Analisando: %s"), item["name"]["en"]))
        if job_cancelled(job):
            break
        procs = [p for p in item.get("procs", []) if p.lower() in running]
        r = _clean_item_public(item)
        r.update({"bytes": 0, "files": 0, "running": procs, "admin_needed": bool(item.get("admin")) and not admin,
                  "refused": [], "sample": [], "status": "nothing"})
        sp = item.get("special")
        if DEMO:
            gb, cnt = CLEAN_DEMO_JUNK.get(cid, (0.0, 0))
            r["bytes"], r["files"] = int(gb * 1024 ** 3), cnt
            if sp == "recycle_old":
                r["sample"] = [{"original": x["original"], "size": x["size"],
                                "deleted_days": int((time.time() - x["deleted"]) / 86400)} for x in _clean_recycle_old_scan()]
            if sp == "dism":
                r["dism"] = clean_dism_analyze(job)
        elif sp == "recycle":
            r["bytes"], r["files"] = clean_recycle_info()
        elif sp == "recycle_old":
            found = _clean_recycle_old_scan()
            r["bytes"], r["files"] = sum(x["size"] for x in found), len(found)
            manifest[cid] = [("recycle", x["i_path"], x["r_path"], x["size"]) for x in found]
            r["sample"] = [{"original": x["original"], "size": x["size"],
                            "deleted_days": int((time.time() - x["deleted"]) / 86400)}
                           for x in sorted(found, key=lambda y: -y["size"])[:20]]
        elif sp == "dism":
            d = clean_dism_analyze(job) if admin else {"ok": False, "reason": "admin"}
            r["dism"] = d
            r["bytes"] = d.get("backups_bytes") or 0
        else:
            targets, refused = _clean_targets(item)
            r["refused"] = [{"root": x["root"], "reason": x["reason"], "text": CLEAN_REFUSE_TEXT.get(x["reason"])}
                            for x in refused]
            files = []
            min_age = item.get("min_age_h", 0) * 3600
            for t in targets:
                for path, size, mtime in _clean_walk(t[0], t[1], t[2], min_age, stop):
                    r["bytes"] += size
                    r["files"] += 1
                    if total_entries < CLEAN_MANIFEST_MAX:
                        files.append((t[0], path, size, mtime, t[3], t[1], t[2]))
                        total_entries += 1
            manifest[cid] = files
            if item.get("per_target_procs"):
                r["running"] = sorted(set(t[3] for t in targets if t[3] and t[3].lower() in running))
        if r["bytes"] or r["files"]:
            r["status"] = "found"
        if item.get("inventory"):
            r["status"] = "inventory_only" if (r["bytes"] or r["files"]) else "nothing"
        elif r["admin_needed"] and (r["bytes"] or r["files"] or sp == "dism"):
            r["status"] = "admin_skipped"
        elif procs and not item.get("per_target_procs") and (r["bytes"] or r["files"]):
            r["status"] = "app_running"
        elif r["refused"] and not (r["bytes"] or r["files"]):
            r["status"] = "refused"
        r["status_text"] = _clean_status_text(r["status"], r["running"])
        out_items.append(r)
    res = {"when": now_iso(), "t": time.time(), "items": out_items, "demo": DEMO, "dry": DRY_RUN, "admin": admin,
           "total_bytes": sum(i["bytes"] for i in out_items if not i["inventory"]),
           "default_bytes": sum(i["bytes"] for i in out_items if i["default"] and not i["inventory"]),
           "recycle_note": L("The Recycle Bin is never selected for you: what is there was deleted by you and cannot "
                             "be brought back after cleaning.",
                             "A Lixeira nunca vem marcada: o que está lá foi apagado por você e não volta depois da "
                             "limpeza.")}
    with _CLEAN_LOCK:
        _CLEAN_STATE["analysis"] = res
        _CLEAN_STATE["manifest"] = {"t": time.time(), "items": manifest}
    job_progress(job, 100, L("Analysis done", "Análise concluída"))
    return res


def _clean_manifest_for(cid, item):
    """(entries, fresh). Entries from the last analysis when younger than CLEAN_MANIFEST_TTL_S, else a re-walk."""
    with _CLEAN_LOCK:
        man = _CLEAN_STATE.get("manifest") or {}
    if man.get("items") is not None and cid in man["items"] and time.time() - man.get("t", 0) < CLEAN_MANIFEST_TTL_S:
        return man["items"][cid], True
    if item.get("special") == "recycle_old":
        return [("recycle", x["i_path"], x["r_path"], x["size"]) for x in _clean_recycle_old_scan()], False
    targets, _refused = _clean_targets(item)
    files = []
    min_age = item.get("min_age_h", 0) * 3600
    for t in targets:
        for path, size, mtime in _clean_walk(t[0], t[1], t[2], min_age):
            files.append((t[0], path, size, mtime, t[3], t[1], t[2]))
    return files, False


def _clean_audit_write(lines):
    if not lines:
        return None
    import gzip
    path = os.path.join(PATHS["logs"], "clean_audit_%s.txt.gz" % ts_compact())
    try:
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return path
    except OSError:
        log_exc("clean audit")
        return None


def clean_run(job, ids):
    """Deletes what clean_analyze() listed for these ids. Honest per item status (see _clean_status_text).
    Demo and dry run only count. -> {when, freed, deleted, skipped, items:{id: {...}}, dry, audit}."""
    ids = [i for i in (ids or []) if i in CLEAN_BY_ID]
    if not ids:
        raise ApiError(400, L("Nothing selected", "Nada selecionado"))
    running = _clean_running()
    admin = _clean_is_admin()
    out = {"when": now_iso(), "freed": 0, "deleted": 0, "skipped": 0, "items": {}, "dry": DRY_RUN, "demo": DEMO,
           "ids": list(ids)}
    audit = []
    stop = (lambda: job_cancelled(job)) if job else None
    for n, cid in enumerate(ids):
        item = CLEAN_BY_ID[cid]
        job_progress(job, int(100.0 * n / max(1, len(ids))), Lf(L("Cleaning: %s", "Limpando: %s"), item["name"]["en"]))
        r = {"freed": 0, "deleted": 0, "skipped": 0, "changed": 0, "status": "nothing", "running": []}
        sp = item.get("special")
        procs = [p for p in item.get("procs", []) if p.lower() in running]
        if job_cancelled(job):
            r["status"] = "cancelled"
        elif item.get("inventory"):
            r["status"] = "inventory_only"
        elif item.get("admin") and not admin and not DRY_RUN:
            r["status"] = "admin_skipped"
        elif procs and not item.get("per_target_procs"):
            r["status"], r["running"] = "app_running", procs
        elif DRY_RUN:
            gb, cnt = CLEAN_DEMO_JUNK.get(cid, (0.0, 0)) if DEMO else (0.0, 0)
            if not DEMO:
                entries, _fresh = _clean_manifest_for(cid, item)
                gb = sum((e[3] if e[0] == "recycle" else e[2]) for e in entries) / 1024.0 ** 3
                cnt = len(entries)
            r.update({"freed": int(gb * 1024 ** 3), "deleted": cnt, "status": "simulated"})
        elif sp == "recycle":
            size, cnt = clean_recycle_info()
            if not cnt:
                r["status"] = "nothing"
            elif _clean_recycle_empty_all():
                r.update({"freed": size, "deleted": cnt, "status": "cleaned"})
                audit.append("RECYCLE BIN EMPTIED: %d items, %d bytes" % (cnt, size))
            else:
                r["status"] = "failed"
        elif sp == "dism":
            d = clean_dism_run(job)
            r["status"] = d.get("status", "error")
            r["detail"] = d.get("detail", "")
        else:
            if sp == "wu":
                if _clean_reboot_pending():
                    r["status"] = "reboot_pending"
            if r["status"] != "reboot_pending":
                restart = []
                if sp == "wu":
                    for svc in ("wuauserv", "bits"):
                        try:
                            if (service_info(svc) or {}).get("status") == "running" and service_stop(svc):
                                restart.append(svc)
                        except Exception:
                            log_exc("stop %s" % svc)
                if sp == "delivery_opt":
                    try:
                        ps_run("Delete-DeliveryOptimizationCache -Force", timeout=180)
                    except Exception:
                        log_exc("Delete-DeliveryOptimizationCache")
                entries, fresh = _clean_manifest_for(cid, item)
                r["from_analysis"] = fresh
                roots = set()
                checked = {}
                for e in entries:
                    if stop is not None and stop():
                        break
                    if e[0] == "recycle":
                        _tag, ip, rp, size = e
                        if _clean_remove_tree(rp):
                            _clean_delete(ip)
                            r["freed"] += size
                            r["deleted"] += 1
                            audit.append("recycle %s" % rp)
                        else:
                            r["skipped"] += 1
                        continue
                    root, path, size, mtime, proc = e[:5]
                    pat = e[5] if len(e) > 5 else "*"
                    rec = e[6] if len(e) > 6 else True
                    if proc and proc.lower() in running:
                        r["skipped"] += 1
                        if proc not in r["running"]:
                            r["running"].append(proc)
                        continue
                    ck = (root, pat, rec)
                    if ck not in checked:
                        # same rules as the analysis (a single named file like MEMORY.DMP is checked as such)
                        checked[ck] = clean_root_check(root, pat, rec)[0]
                    if not checked[ck] or not _clean_path_in_target(path, root, pat, rec):
                        r["skipped"] += 1
                        continue
                    if _clean_prunable(root, pat, rec):
                        roots.add(root)
                    st = _clean_delete(path, size, mtime)
                    if st == "deleted":
                        r["freed"] += size
                        r["deleted"] += 1
                        audit.append(path)
                    elif st == "changed":
                        r["changed"] += 1
                    else:
                        r["skipped"] += 1
                for root in roots:
                    _clean_prune(root, item.get("min_age_h", 0) * 3600)
                for svc in restart:
                    try:
                        service_start(svc)
                    except Exception:
                        log_exc("restart %s" % svc)
                if r["deleted"] and not r["skipped"]:
                    r["status"] = "cleaned"
                elif r["deleted"]:
                    r["status"] = "partial"
                elif r["skipped"]:
                    r["status"] = "app_running" if r["running"] else "failed"
                else:
                    r["status"] = "nothing"
        r["status_text"] = _clean_status_text(r["status"], r["running"])
        out["items"][cid] = r
        out["freed"] += r["freed"]
        out["deleted"] += r["deleted"]
        out["skipped"] += r["skipped"]
    out["audit"] = anonymize_path(_clean_audit_write(audit) or "") or None
    out["cleaned_ids"] = [k for k, v in out["items"].items() if v["status"] in ("cleaned", "partial")]
    out["not_cleaned"] = dict((k, v["status"]) for k, v in out["items"].items()
                              if v["status"] not in ("cleaned", "partial", "simulated"))
    logs = read_json(CLEAN_LOG_FILE, []) or []
    if not isinstance(logs, list):
        logs = []
    logs.append({"when": out["when"], "freed": out["freed"], "deleted": out["deleted"], "skipped": out["skipped"],
                 "ids": list(ids), "dry": DRY_RUN, "demo": DEMO,
                 "items": dict((k, {"status": v["status"], "freed": v["freed"], "deleted": v["deleted"],
                                    "skipped": v["skipped"]}) for k, v in out["items"].items()),
                 "irreversible": [k for k in ids if CLEAN_BY_ID[k].get("irreversible")
                                  and out["items"][k]["status"] in ("cleaned", "partial")]})
    write_json(CLEAN_LOG_FILE, logs[-100:])
    log("cleaner: %d files, %.1f MB freed, %d skipped%s; not cleaned: %s" % (
        out["deleted"], out["freed"] / 1048576.0, out["skipped"], " (simulated)" if DRY_RUN else "",
        ", ".join("%s=%s" % kv for kv in out["not_cleaned"].items()) or "none"))
    job_progress(job, 100, L("Cleaning done", "Limpeza concluída"))
    with _CLEAN_LOCK:
        _CLEAN_STATE["manifest"] = {}
    return out


def clean_log_entries(limit=20):
    logs = read_json(CLEAN_LOG_FILE, []) or []
    return logs[-limit:] if isinstance(logs, list) else []


# ---- disk analyzer -----------------------------------------------------------------------------------------------

def _clean_disk_register(path, label=None):
    key = "d" + hashlib.sha1(os.path.normcase(path).encode("utf-8", "replace")).hexdigest()[:12]
    with _CLEAN_LOCK:
        _CLEAN_STATE["disk_ids"][key] = path
    return {"id": key, "path": path, "label": label or path}


_CLEAN_K32 = {}


def _clean_alloc_size(path, logical):
    """Allocated size on disk (compressed / sparse files are smaller). Windows only, else logical."""
    if not IS_WIN:
        return logical
    try:
        hi = ctypes.c_uint32(0)
        fn = _CLEAN_K32.get("gcfs")
        if fn is None:
            fn = ctypes.WinDLL("kernel32", use_last_error=True).GetCompressedFileSizeW
            fn.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
            fn.restype = ctypes.c_uint32
            _CLEAN_K32["gcfs"] = fn
        ctypes.set_last_error(0)  # 0xFFFFFFFF is also a valid low DWORD; only a nonzero last error means failure
        lo = fn(_clean_long(path), ctypes.byref(hi))
        if lo == 0xFFFFFFFF and ctypes.get_last_error() != 0:
            return logical
        return (hi.value << 32) + lo
    except Exception:
        return logical


def clean_disk_roots():
    """Quick: drives + common heavy folders, each with an opaque id usable as /api/disk?root=<id>."""
    roots = []
    drives = []
    try:
        drives = drives_info() or []
    except Exception:
        log_exc("drives_info")
    for d in drives:
        letter = (d.get("letter") or "").rstrip(":\\")
        if letter:
            roots.append(_clean_disk_register(letter + ":\\", L("Drive %s:" % letter, "Disco %s:" % letter)))
    if not roots:
        roots.append(_clean_disk_register("C:\\" if (IS_WIN or DEMO) else os.path.abspath(os.sep), L("Drive C:", "Disco C:")))
    home = r"C:\Users\andre" if (DEMO and not IS_WIN) else _clean_home()
    for sub, lab in (("", L("Your user folder", "Sua pasta de usuário")), ("Downloads", L("Downloads", "Downloads")),
                     ("Videos", L("Videos", "Vídeos")), (r"AppData\Local", L("AppData Local", "AppData Local")),
                     ("anaconda3", L("Anaconda", "Anaconda"))):
        p = (home + "\\" + sub if not IS_WIN else os.path.join(home, sub)) if sub else home
        if DEMO or os.path.isdir(p):
            roots.append(_clean_disk_register(p, lab))
    for lib in _clean_steam_libraries():
        p = os.path.join(lib, "steamapps", "common")
        if os.path.isdir(p):
            roots.append(_clean_disk_register(p, L("Steam games (%s)" % lib, "Jogos Steam (%s)" % lib)))
    specials = []
    rb = clean_recycle_info()
    specials.append({"name": L("Recycle Bin", "Lixeira"), "bytes": rb[0], "items": rb[1]})
    try:
        hib = hibernate_info() or {}
        if hib.get("size"):
            specials.append({"name": L("Hibernation file (hiberfil.sys)", "Arquivo de hibernação (hiberfil.sys)"),
                             "bytes": hib.get("size"), "type": hib.get("type")})
    except Exception:
        pass
    return {"drives": drives, "roots": roots, "specials": specials, "last": _CLEAN_STATE.get("disk_last")}


def _clean_disk_demo(root):
    if re.match(r"^[A-Za-z]:\\?$", root):
        kids = (("Users", 612.4, 1210400), ("Program Files (x86)", 96.3, 210331), ("Windows", 38.1, 412001),
                ("Program Files", 31.7, 160220), ("hiberfil.sys", 15.9, 1), ("ProgramData", 9.8, 80211),
                ("pagefile.sys", 2.5, 1), ("NVIDIA", 0.2, 5))
        big = ((15.9, "hiberfil.sys"), (2.5, "pagefile.sys"), (38.2, r"Users\andre\Videos\ranked_match_4k.mp4"),
               (22.9, r"Users\andre\Videos\clip_2026-08-01.mp4"), (9.8, r"Users\andre\Downloads\Win11_25H2.iso"))
    else:
        kids = (("Videos", 122.8, 311), ("AppData", 61.2, 402113), ("Downloads", 47.1, 1830), ("Documents", 38.5, 21004),
                ("Pictures", 12.9, 9321), ("anaconda3", 9.4, 188240), ("OneDrive", 5.2, 2201), (".cache", 3.1, 8120),
                ("spyder", 0.4, 2310))
        big = ((38.2, r"Videos\ranked_match_4k.mp4"), (22.9, r"Videos\clip_2026-08-01.mp4"),
               (9.8, r"Downloads\Win11_25H2.iso"), (6.1, r"Downloads\CS2_demos.zip"),
               (4.4, r"AppData\Local\Temp\driver_installer.exe"))
    children = []
    for n, g, f in kids:
        p = os.path.join(root, n) if IS_WIN else root.rstrip("\\") + "\\" + n
        c = _clean_disk_register(p, n)
        c.update({"bytes": int(g * 1024 ** 3), "files": f})
        children.append(c)
    largest = sorted(({"path": (root.rstrip("\\") + "\\" + p), "bytes": int(g * 1024 ** 3), "alloc": int(g * 1024 ** 3)}
                      for g, p in big), key=lambda x: -x["bytes"])
    return {"root": root, "total": sum(c["bytes"] for c in children), "files": sum(c["files"] for c in children),
            "children": children, "largest": largest, "complete": True, "inaccessible": 0, "demo": True}


def clean_disk_scan(job, root_id, top_n=40):
    """Size of every first-level folder under the root and the largest files. Never follows links / junctions.
    root_id is an opaque id from clean_disk_roots() or from a previous scan's children (drill-down)."""
    with _CLEAN_LOCK:
        root = _CLEAN_STATE["disk_ids"].get(root_id)
    if not root:
        raise ApiError(404, L("Unknown folder id. Reload the disk page.", "Pasta desconhecida. Recarregue a página do disco."))
    import heapq
    if DEMO:
        res = _clean_disk_demo(root)
        _CLEAN_STATE["disk_last"] = {"root": root, "when": now_iso(), "total": res["total"]}
        return res
    total = files = inaccessible = 0
    child = {}
    big = []
    stack = [(root, None)]
    stopped = False
    while stack and not stopped:
        d, top = stack.pop()
        try:
            it = os.scandir(_clean_long(d))
        except OSError:
            inaccessible += 1
            continue
        with it:
            for e in it:
                if job_cancelled(job):
                    stopped = True
                    break
                try:
                    if _clean_entry_is_link(e):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append((e.path, top or e.path))
                        continue
                    sz = e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                total += sz
                files += 1
                c = child.setdefault(top or e.path, [0, 0])
                c[0] += sz
                c[1] += 1
                if len(big) < top_n:
                    heapq.heappush(big, (sz, e.path))
                elif sz > big[0][0]:
                    heapq.heapreplace(big, (sz, e.path))
                if files % 20000 == 0:
                    job_progress(job, min(95, 5 + files // 20000), Lf(L("%d files, %s", "%d arquivos, %s"), files, fmt_bytes(total)))
    children = []
    for p, v in sorted(child.items(), key=lambda kv: -kv[1][0])[:80]:
        c = _clean_disk_register(p, os.path.basename(p) or p)
        c.update({"bytes": v[0], "files": v[1], "is_dir": os.path.isdir(p)})
        children.append(c)
    largest = [{"path": p, "bytes": s, "alloc": _clean_alloc_size(p, s)} for s, p in sorted(big, reverse=True)]
    res = {"root": root, "total": total, "files": files, "children": children, "largest": largest,
           "complete": not stopped, "inaccessible": inaccessible,
           "note": L("Logical sizes. Hard links (WinSxS, conda) can be counted twice; folders VOLT could not open are "
                     "counted in 'inaccessible'.",
                     "Tamanhos lógicos. Hard links (WinSxS, conda) podem contar duas vezes; pastas que o VOLT não "
                     "conseguiu abrir entram em 'inacessíveis'.")}
    _CLEAN_STATE["disk_last"] = {"root": root, "when": now_iso(), "total": total}
    return res


# ---- journal helpers --------------------------------------------------------------------------------------------
# Startup, service and GPU-preference changes are written ONLY through B2's journal-aware helper journal_apply_op
# (write-ahead entry, read-back verification, 3-way revert), with the same item ids B2 uses for catalog / legacy
# entries ("startup:<hash>", "svc:<name>", "game_gpu_pref:<hash>"). When journal_apply_op is missing the change goes
# to cat_apply with a dynamic id "<kind>:<target>=<value>"; when both are missing nothing is changed.

CLEAN_GPU_PREF_PATH = r"Software\Microsoft\DirectX\UserGpuPreferences"
CLEAN_SVC_START_JR = {"auto": "automatic", "delayed": "automatic", "manual": "manual", "disabled": "disabled"}


def clean_change_id(kind, target, value):
    """Dynamic catalog id (fallback path): '<kind>:<target>=<value>'."""
    return "%s:%s=%s" % (kind, target, value)


def _clean_item_id(kind, target):
    if kind == "service":
        return "svc:" + str(target).lower()
    fh = globals().get("fix_hash")
    try:
        h = fh(target) if callable(fh) else None
    except Exception:
        h = None
    if not h:
        h = hashlib.sha1(str(target).lower().encode("utf-8", "replace")).hexdigest()[:10]
    return ("startup:" if kind == "startup" else "game_gpu_pref:") + str(h)


def _clean_journal_applied(kind, target):
    """Applied journal entries for this target (VOLT 3 and kept VOLT 2 legacy ones)."""
    try:
        return list(journal_item_entries(_clean_item_id(kind, target)) or [])
    except Exception:
        return []


def _clean_jr_spec(kind, target, value, name=None):
    """(journal kind, op, after) for one change."""
    if kind == "startup":
        return "startup", {"id": target, "name": name}, {"enabled": value == "on"}
    if kind == "service":
        after = {"start": CLEAN_SVC_START_JR[value]}
        if value in ("auto", "delayed"):
            after["delayed"] = value == "delayed"
        if value == "disabled":
            after["running"] = False
        return "service", {"name": target}, after
    return ("reg_pair", {"hive": "HKCU", "path": CLEAN_GPU_PREF_PATH, "name": target, "pair": "GpuPreference"},
            None if value == "default" else str(value))


def _clean_same(jkind, before, after):
    if jkind == "startup":
        return (before or {}).get("enabled") is not None and (before or {}).get("enabled") == (after or {}).get("enabled")
    if jkind == "service":
        b, a = before or {}, after or {}
        if b.get("start") != a.get("start"):
            return False
        return b.get("start") != "automatic" or bool(b.get("delayed")) == bool(a.get("delayed"))
    return (before is None and after is None) or (before is not None and after is not None and str(before) == str(after))


def _clean_catalog_change(kind, target, value, name=None, label_l=None):
    """Applies one change through the journal. When VOLT (3 or legacy 2) changed this target before and the wanted
    value is what Windows had then, that entry is reverted (3-way) instead of stacking a new one.
    -> {how, ok, status, message, entry}"""
    jkind, op, after = _clean_jr_spec(kind, target, value, name)
    item = _clean_item_id(kind, target)
    try:
        for e in reversed(_clean_journal_applied(kind, target)):
            if _clean_same(jkind, e.get("before"), after):
                rr = (journal_revert_ids([e["id"]]) or [{}])[0]
                return {"how": "revert", "entry": e.get("id"), "ok": rr.get("result") in ("reverted", "already"),
                        "status": rr.get("result"), "message": rr.get("message")}
        res = journal_apply_op(jkind, op, after, "cleaner:%s" % kind, label_l=label_l, item=item)
        return {"how": "apply", "entry": res.get("entry"), "ok": bool(res.get("ok")), "status": res.get("status"),
                "message": res.get("message")}
    except NameError:
        pass
    try:
        res = cat_apply(None, [clean_change_id(kind, target, value)])
        return {"how": "catalog", "ok": None, "status": "unknown", "result": res, "message": None}
    except NameError:
        raise ApiError(501, L("The change journal is not available in this build, nothing was changed.",
                              "O diário de mudanças não está disponível nesta versão, nada foi alterado."))


def _clean_overlay_after(kind, target):
    """In demo / dry run the probes show the baseline; the journal's simulated value is overlaid so the UI shows it."""
    if not DRY_RUN:
        return None
    ents = _clean_journal_applied(kind, target)
    return ents[-1].get("after") if ents else None


def _clean_result_message(res):
    if DRY_RUN and res.get("ok"):
        return L("Simulated and journaled: nothing changed on Windows.", "Simulado e registrado no diário: nada mudou no Windows.")
    return res.get("message") or (L("Done (read back from Windows).", "Feito (conferido no Windows).") if res.get("ok") else
                                  L("Not confirmed by Windows.", "Não confirmado pelo Windows."))


# ---- startup manager ---------------------------------------------------------------------------------------------

CLEAN_WANT_OFF_RX = re.compile(r"(\bepicgameslauncher\b|\bepic games launcher\b|\bcurseforge\b|hyperx|ngenuity|"
                               r"\bmsteams\b|\bteams\b)", re.I)
CLEAN_STARTUP_RULES = [
    (r"\b(hpseu\w*|hp ?system ?event)", "keep", L("HP System Event Utility: makes the Fn keys work.",
                                                   "HP System Event Utility: faz as teclas Fn funcionarem.")),
    (r"\b(securityhealth|windows ?defender)\b", "keep", L("Windows Security tray icon.", "Ícone da Segurança do Windows.")),
    (r"\b(rtkaud\w*|realtek|nahimic|dolby|synaptics|elan\w*|etdctrl|igfxem\w*)\b", "keep",
     L("Audio / input driver helper.", "Auxiliar de driver de áudio / entrada.")),
    (r"\b(nvidia|nvbackend|nvcontainer)\b", "keep", L("NVIDIA driver component.", "Componente do driver NVIDIA.")),
    (r"\b(razer ?synapse|corsair|icue|steelseries|wooting|vxe)\b", "keep",
     L("Device software that may hold your device settings.", "Software do periférico, pode guardar as configurações.")),
    (r"\b(lghub|logitech|g ?hub)\b", "maybe",
     L("Logitech G HUB. Your mouse is a VXE; if no Logitech device needs it, it can stay off at logon.",
       "Logitech G HUB. Seu mouse é VXE; se nenhum aparelho Logitech precisar, pode ficar fora da inicialização.")),
    (r"\b(sophos ?connect|openvpn\w*|org\.openvpn\.client|windscribe|x-?vpn|wireguard|nordvpn|expressvpn|protonvpn|"
     r"forticlient|globalprotect|anyconnect)\b", "maybe",
     L("VPN client (not an antivirus). Keep at logon only the one you use for work; the others can be opened when needed.",
       "Cliente de VPN (não é antivírus). Deixe na inicialização só o que você usa no trabalho; os outros dá para abrir "
       "quando precisar.")),
    (r"\b(microsoft\.lists|onedrive\.sync\.service)\b", "maybe",
     L("Microsoft Lists offline sync (about 850 MB RAM on your PC). Off at logon is fine if you do not use Lists offline.",
       "Sincronização offline do Microsoft Lists (cerca de 850 MB de RAM no seu PC). Pode ficar fora se você não usa o Lists offline.")),
    (r"\b(onedrive)\b", "keep", L("OneDrive: your work exports sync through it.", "OneDrive: seus exports do trabalho sincronizam por ele.")),
    (r"\b(intel.{0,3}graphics ?software|igcctray)\b", "maybe",
     L("Intel graphics tray. The driver works without it.", "Bandeja da Intel. O driver funciona sem ela.")),
    (r"\b(yourphone|crossdevice|phone ?link)\b", "maybe",
     L("Phone Link. Keep it if you use phone notifications or calls on the PC.",
       "Vincular ao Celular. Mantenha se você usa notificações ou chamadas do celular no PC.")),
    (r"\b(myhp|hppchardwarediagnostics\w*|hp ?support ?assistant)\b", "off",
     L("HP app background task. The app still opens when you click it.", "Tarefa em segundo plano de app da HP. O app continua abrindo quando você clica.")),
    (r"\b(spotify\w*|epicgameslauncher|riot ?client\w*|eadesktop|ea ?app|origin\.exe|ubisoft|uplay|battle\.?net|"
     r"gog ?galaxy|microsoftedgeautolaunch\w*|opera\w* ?assistant|browser ?assistant|adobe\w*|acrobat|"
     r"creative ?cloud|itunes\w*|skype|cortana|msteams|teams|zoom|grammarly|docker|anydesk|teamviewer|"
     r"ccleaner\w*|utorrent|qbittorrent|curseforge|driver ?booster|m365companions|discord|steam)\b", "off",
     L("Launcher or app that does not need to start with Windows; it opens normally when you use it.",
       "Launcher ou app que não precisa iniciar com o Windows; abre normalmente quando você usa.")),
]


def clean_startup_verdict(entry):
    """(verdict 'keep'|'off'|'maybe'|None, why L, wanted_off bool). Word-bounded (R2 finding 7)."""
    text = " ".join(str(entry.get(k) or "") for k in ("name", "command", "exe", "id"))
    wanted = bool(CLEAN_WANT_OFF_RX.search(" ".join(str(entry.get(k) or "") for k in ("name", "id"))))
    if wanted:
        return "off", L("You asked VOLT to keep this out of Windows startup.", "Você pediu para o VOLT manter isto fora da inicialização."), True
    for pat, verdict, why in CLEAN_STARTUP_RULES:
        if re.search(pat, text, re.I):
            return verdict, why, False
    return None, None, False


def clean_startup_list():
    try:
        entries = startup_entries() or []
    except NameError:
        raise ApiError(501, L("Startup probe not available in this build", "Leitura da inicialização indisponível nesta versão"))
    out = []
    for e in entries:
        v, why, wanted = clean_startup_verdict(e)
        row = dict(e)
        ov = _clean_overlay_after("startup", e.get("id"))
        if isinstance(ov, dict) and ov.get("enabled") is not None:
            row["enabled"] = bool(ov["enabled"])
        jr = _clean_journal_applied("startup", e.get("id"))
        row.update({"verdict": v, "why": why, "wanted_off": wanted,
                    "violation": bool(wanted and row.get("enabled")),
                    "changed_by_volt": bool(jr), "legacy_v2": any(x.get("source") == "legacy_v2" for x in jr)})
        out.append(row)
    order = {"off": 0, "maybe": 1, None: 2, "keep": 3}
    out.sort(key=lambda r: (not r.get("enabled"), order.get(r["verdict"], 2), str(r.get("name", "")).lower()))
    viol = [r for r in out if r["violation"]]
    return {"entries": out, "enabled": sum(1 for r in out if r.get("enabled")), "total": len(out),
            "violations": [{"id": r["id"], "name": r.get("name")} for r in viol],
            "verdict": (Lf(L("%d of your 'keep off' apps came back at logon (an update re-added them).",
                             "%d dos apps que você quer fora voltaram à inicialização (uma atualização os recolocou)."),
                           len(viol)) if viol else
                        L("Your 'keep off' list is respected.", "Sua lista de 'manter fora' está respeitada.")),
            "wanted_off_names": ["Epic Games Launcher", "CurseForge", "HyperX NGenuity", "Microsoft Teams"]}


def clean_startup_set(entry_id, enabled):
    entries = (clean_startup_list() or {}).get("entries", [])
    cur = [e for e in entries if e.get("id") == entry_id]
    if not cur:
        raise ApiError(404, L("Unknown startup entry. Reload the list.", "Item de inicialização desconhecido. Recarregue a lista."))
    want = bool(enabled)
    if bool(cur[0].get("enabled")) == want:
        return {"ok": True, "changed": False, "entry": cur[0]}
    res = _clean_catalog_change("startup", entry_id, "on" if want else "off", name=cur[0].get("name"),
                                label_l=L("%s %s at logon" % (cur[0].get("name"), "on" if want else "off"),
                                  "%s %s na inicialização" % (cur[0].get("name"), "ligado" if want else "desligado")))
    after = [e for e in (clean_startup_list() or {}).get("entries", []) if e.get("id") == entry_id]
    ok = bool(res.get("ok")) and bool(after) and bool(after[0].get("enabled")) == want
    return {"ok": ok, "changed": ok, "entry": after[0] if after else None, "journal": res, "simulated": DRY_RUN,
            "message": _clean_result_message(dict(res, ok=ok))}


# ---- services manager (S10 section 2) ----------------------------------------------------------------------------

def _clean_svc(name, rec, default, why, breaks):
    return {"name": name, "rec": rec, "default": default, "why": why, "breaks": breaks}


_SV_NONE = L("Nothing you would notice.", "Nada que você notaria.")
_SV_WU = L("Windows Update stops working.", "O Windows Update para de funcionar.")
_SV_XBOX = L("Game Pass, Xbox sign-in, cloud saves and Xbox controllers.", "Game Pass, login Xbox, saves na nuvem e controles Xbox.")
CLEAN_SERVICES = [
    _clean_svc("DiagTrack", "disable", "auto", L("Windows telemetry. Used about 5.5% CPU in your idle sample.",
                                          "Telemetria do Windows. Usou cerca de 5,5% de CPU na sua amostra em repouso."),
        L("Windows Insider builds and 'tailored experiences'. Windows Update keeps working.",
          "Builds do Windows Insider e 'experiências personalizadas'. O Windows Update continua funcionando.")),
    _clean_svc("HpTouchpointAnalyticsService", "disable", "auto",
        L("HP Insights Analytics: HP telemetry, known to cause CPU spikes after boot.",
          "HP Insights Analytics: telemetria da HP, conhecida por picos de CPU depois de ligar."), _SV_NONE),
    _clean_svc("MapsBroker", "manual", "delayed", L("Offline maps updater. Manual start is enough.", "Atualizador de mapas offline. Início manual basta."),
        L("Offline maps in the Maps app update only when opened.", "Mapas offline do app Mapas só atualizam quando abertos.")),
    _clean_svc("TrkWks", "manual", "auto", L("Repairs shortcuts across drives. Manual start is enough.",
                                       "Conserta atalhos entre discos. Início manual basta."),
        L("Shortcuts to files moved between drives may not repair themselves.",
          "Atalhos para arquivos movidos entre discos podem não se consertar sozinhos.")),
    _clean_svc("PcaSvc", "offer_manual", "auto", L("Program Compatibility Assistant (popups for old installers). Small gain.",
                                            "Assistente de Compatibilidade (avisos de instaladores antigos). Ganho pequeno."),
        L("No compatibility popups for old programs.", "Sem avisos de compatibilidade para programas antigos.")),
    _clean_svc("Spooler", "offer_disable", "auto", L("Print Spooler. Only if you never print. Security hardening, no speed gain.",
                                              "Spooler de impressão. Só se você nunca imprime. Segurança, sem ganho de velocidade."),
        L("All printing, including 'Microsoft Print to PDF'.", "Toda impressão, inclusive 'Microsoft Print to PDF'.")),
    _clean_svc("dmwappushservice", "keep", "manual", L("Needed if your work enrolls this laptop in Intune / MDM. Costs nothing idle.",
                                                "Necessário se o trabalho gerencia este notebook pelo Intune / MDM. Não custa nada parado."),
        L("Work device management.", "Gerenciamento do dispositivo pelo trabalho.")),
    _clean_svc("RetailDemo", "info", "manual", L("Store demo mode. Already idle, nothing to gain.", "Modo demonstração de loja. Já parado, nada a ganhar."), _SV_NONE),
    _clean_svc("WSearch", "info", "delayed", L("Windows Search indexer. If it is disabled and search feels slow, set it back to Automatic (Delayed).",
                                        "Indexador da Pesquisa do Windows. Se estiver desativado e a busca ficar lenta, volte para Automático (Atraso)."),
        L("Start menu and Explorer search get slow and incomplete.", "A busca do Iniciar e do Explorer fica lenta e incompleta.")),
    _clean_svc("SysMain", "never", "auto", L("Keeps apps you use in memory. With 40 GB RAM and an NVMe there is nothing to gain.",
                                      "Mantém na memória os apps que você usa. Com 40 GB de RAM e NVMe não há o que ganhar."),
        L("Apps open slower.", "Apps abrem mais devagar.")),
    _clean_svc("WerSvc", "never", "manual", L("Error reporting: keeps the crash data that helps diagnose game crashes.",
                                       "Relatório de erros: guarda os dados que ajudam a diagnosticar jogos que travam."),
        L("Crash reports and dumps.", "Relatórios de travamento e dumps.")),
    _clean_svc("DoSvc", "never", "delayed", L("Delivery Optimization. Needed by Store and Update downloads.",
                                       "Otimização de Entrega. Necessário para downloads da Loja e do Update."), _SV_WU),
    _clean_svc("WaaSMedicSvc", "never", "manual", L("Windows Update self-repair (protected).", "Autorreparo do Windows Update (protegido)."), _SV_WU),
    _clean_svc("wuauserv", "never", "manual", L("Windows Update.", "Windows Update."), _SV_WU),
    _clean_svc("UsoSvc", "never", "delayed", L("Update orchestrator.", "Orquestrador de atualizações."), _SV_WU),
    _clean_svc("BITS", "never", "manual", L("Background downloads for Windows Update.", "Downloads em segundo plano do Windows Update."), _SV_WU),
    _clean_svc("XblAuthManager", "never", "manual", L("Xbox sign-in. Already starts only on demand.", "Login Xbox. Já inicia só quando preciso."), _SV_XBOX),
    _clean_svc("XblGameSave", "never", "manual", L("Xbox cloud saves. Already on demand.", "Saves na nuvem do Xbox. Já sob demanda."), _SV_XBOX),
    _clean_svc("XboxNetApiSvc", "never", "manual", L("Xbox networking. Already on demand.", "Rede do Xbox. Já sob demanda."), _SV_XBOX),
    _clean_svc("XboxGipSvc", "never", "manual", L("Xbox accessories. Already on demand.", "Acessórios Xbox. Já sob demanda."), _SV_XBOX),
    _clean_svc("edgeupdate", "never", "delayed", L("Edge and WebView2 security updates (VOLT's own window uses Edge).",
                                            "Atualizações de segurança do Edge e WebView2 (a janela do VOLT usa o Edge)."),
        L("Edge security updates.", "Atualizações de segurança do Edge.")),
    _clean_svc("ClickToRunSvc", "never", "auto", L("Office install and updates. Disabling breaks Office.",
                                            "Instalação e atualizações do Office. Desativar quebra o Office."),
        L("Office stops opening.", "O Office para de abrir.")),
    _clean_svc("BEService", "never", "manual", L("BattlEye anti-cheat. Starts with the game.", "Anti-cheat BattlEye. Inicia com o jogo."),
        L("Games protected by BattlEye.", "Jogos protegidos pelo BattlEye.")),
    _clean_svc("EasyAntiCheat_EOS", "never", "manual", L("Easy Anti-Cheat. Starts with the game.", "Easy Anti-Cheat. Inicia com o jogo."),
        L("Games protected by Easy Anti-Cheat.", "Jogos protegidos pelo Easy Anti-Cheat.")),
    _clean_svc("EasyAntiCheat", "never", "manual", L("Easy Anti-Cheat (older). Starts with the game.", "Easy Anti-Cheat (antigo). Inicia com o jogo."),
        L("Games protected by Easy Anti-Cheat.", "Jogos protegidos pelo Easy Anti-Cheat.")),
]
CLEAN_REC_TEXT = {
    "disable": L("Recommended: disable", "Recomendado: desativar"),
    "manual": L("Recommended: manual start", "Recomendado: início manual"),
    "offer_manual": L("Optional: manual start", "Opcional: início manual"),
    "offer_disable": L("Optional: disable if you never use it", "Opcional: desativar se nunca usa"),
    "keep": L("Keep as is", "Manter como está"),
    "info": L("Information only", "Só informação"),
    "never": L("Never change (breaks things)", "Nunca mexer (quebra coisas)"),
}
CLEAN_START_VALUES = ("auto", "delayed", "manual", "disabled")


def _clean_norm_start(info):
    s = str((info or {}).get("start") or "").lower()
    if s in ("automatic", "auto", "2"):
        return "delayed" if (info or {}).get("delayed") else "auto"
    if s in ("delayed", "auto_delayed", "automatic (delayed start)"):
        return "delayed"
    if s in ("manual", "demand", "3"):
        return "manual"
    if s in ("disabled", "4"):
        return "disabled"
    return s or None


def _clean_service_start(name, info=None):
    """Normalized start type; in demo / dry run the journal's simulated value wins."""
    ov = _clean_overlay_after("service", name)
    if isinstance(ov, dict) and ov.get("start"):
        return _clean_norm_start(ov)
    if info is None:
        info = service_info(name) or {}
    return _clean_norm_start(info)


def _clean_rec_target(rec):
    return {"disable": "disabled", "manual": "manual", "offer_manual": "manual", "offer_disable": "disabled"}.get(rec)


def _clean_dynamic_hp_services():
    """HP / OMEN services found by display name (S10 2.3). Windows only; demo shows none (honest)."""
    if not IS_WIN or DEMO:
        return []
    try:
        data = ps_json("Get-CimInstance Win32_Service | Where-Object { $_.DisplayName -like 'HP *' -or "
                       "$_.DisplayName -like 'OMEN*' } | Select-Object Name,DisplayName | ConvertTo-Json -Compress", timeout=60)
    except Exception:
        log_exc("hp services list")
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for s in data or []:
        name, disp = str(s.get("Name") or ""), str(s.get("DisplayName") or "")
        if not name or any(name.lower() == c["name"].lower() for c in CLEAN_SERVICES):
            continue
        t = (name + " " + disp).lower()
        if re.search(r"analytics|telemetry|insights", t):
            rec, why = "disable", L("HP telemetry service.", "Serviço de telemetria da HP.")
        elif re.search(r"system ?event|hpseu", t):
            rec, why = "keep", L("Fn keys / hotkeys.", "Teclas Fn / atalhos.")
        elif re.search(r"\bhsa\b|comm ?recovery|sure ?connect", t):
            rec, why = "offer_manual", L("HP helper service. Manual start is enough on a wired PC.",
                                         "Serviço auxiliar da HP. Início manual basta em PC com cabo.")
        else:
            rec, why = "info", L("HP service.", "Serviço da HP.")
        out.append(_clean_svc(name, rec, None, why, _SV_NONE))
    return out


def _clean_service_defs():
    return CLEAN_SERVICES + _clean_dynamic_hp_services()


def clean_services_list():
    out = []
    for d in _clean_service_defs():
        try:
            info = service_info(d["name"]) or {}
        except NameError:
            raise ApiError(501, L("Service probe not available in this build", "Leitura de serviços indisponível nesta versão"))
        except Exception:
            log_exc("service_info %s" % d["name"])
            info = {}
        if info and info.get("exists") is False:
            continue
        if not info:
            continue
        cur = _clean_service_start(d["name"], info)
        target = _clean_rec_target(d["rec"])
        row = {"name": d["name"], "display": info.get("display") or d["name"], "start": cur,
               "status": info.get("status"), "rec": d["rec"], "rec_text": CLEAN_REC_TEXT.get(d["rec"]),
               "why": d["why"], "breaks": d["breaks"], "default": d["default"], "target": target,
               "at_target": (target is None) or cur == target,
               "changed_by_volt": bool(_clean_journal_applied("service", d["name"])),
               "allowed": [s for s in CLEAN_START_VALUES if d["rec"] != "never" or s == d["default"]]}
        if d["rec"] == "never" and d["default"] and cur != d["default"] and cur == "disabled":
            row["warning"] = L("This was disabled by some tool. VOLT recommends restoring the Windows default.",
                               "Isto foi desativado por alguma ferramenta. O VOLT recomenda voltar ao padrão do Windows.")
        out.append(row)
    order = {"disable": 0, "manual": 1, "offer_manual": 2, "offer_disable": 3, "info": 4, "keep": 5, "never": 6}
    out.sort(key=lambda r: (r["at_target"], order.get(r["rec"], 9), r["name"].lower()))
    return {"services": out, "pending": sum(1 for r in out if not r["at_target"] and r["rec"] in ("disable", "manual"))}


def clean_services_set(name, start):
    start = str(start or "").lower()
    if start == "automatic":
        start = "auto"
    if start not in CLEAN_START_VALUES:
        raise ApiError(400, L("Invalid start type", "Tipo de inicialização inválido"))
    defs = [d for d in _clean_service_defs() if d["name"].lower() == str(name or "").lower()]
    if not defs:
        raise ApiError(404, L("VOLT only changes services from its own list.", "O VOLT só altera serviços da própria lista."))
    d = defs[0]
    if d["rec"] == "never" and start != d["default"]:
        raise ApiError(400, L("This service must not be changed: %s" % d["breaks"]["en"],
                              "Este serviço não deve ser alterado: %s" % d["breaks"]["pt"]))
    before = _clean_service_start(d["name"])
    if before == start:
        return {"ok": True, "changed": False, "start": before}
    res = _clean_catalog_change("service", d["name"], start,
                                label_l=L("Service %s: %s" % (d["name"], start), "Serviço %s: %s" % (d["name"], start)))
    after = _clean_service_start(d["name"])
    ok = bool(res.get("ok")) and after == start
    return {"ok": ok, "changed": ok, "before": before, "start": after, "journal": res, "simulated": DRY_RUN,
            "message": _clean_result_message(dict(res, ok=ok))}


# ---- programs manager --------------------------------------------------------------------------------------------

CLEAN_AV_RX = re.compile(r"\b(mcafee (livesafe|total protection|antivirus)|norton|avast|avg antivirus|kaspersky|bitdefender|"
                         r"eset|webroot|trend micro|sophos (home|endpoint|anti-?virus|intercept)|panda)\b", re.I)
CLEAN_VPN_RX = re.compile(r"\b(vpn|openvpn|wireguard|windscribe|sophos connect|nordvpn|expressvpn|protonvpn|surfshark|"
                          r"x-vpn|forticlient|globalprotect|anyconnect|cisco secure client|zscaler)\b", re.I)
CLEAN_PROGRAM_RULES = [
    (r"\bhp connection optimizer\b|\bhp sure connect\b", "offer", "oem",
     L("HP Sure Connect: restarts a stuck network driver. You use wired Ethernet, so it adds little.",
       "HP Sure Connect: reinicia driver de rede travado. Você usa cabo, então ajuda pouco.")),
    (r"\bhp documentation\b", "offer", "oem", L("HP manuals installed locally. Available online.", "Manuais da HP instalados no PC. Estão disponíveis online.")),
    (r"\bhp ?privacy ?settings\b|hpprivacysettings", "offer", "oem", L("HP privacy prompts app. Safe to remove.", "App de avisos de privacidade da HP. Pode remover.")),
    (r"\bwebadvisor\b", "offer", "bloat", L("McAfee WebAdvisor: browser add-on that came with the PC. Not an antivirus.",
                                             "McAfee WebAdvisor: extensão de navegador que veio com o PC. Não é antivírus.")),
    (r"\bhp (one agent|insights)\b", "offer", "oem", L("HP telemetry agent, linked to CPU spikes after boot.",
                                                       "Agente de telemetria da HP, ligado a picos de CPU depois de ligar.")),
    (r"\bhp system event utility\b|hpseu", "keep", "oem", L("Makes the Fn keys work. Keep.", "Faz as teclas Fn funcionarem. Mantenha.")),
    (r"\bsophos ssl vpn client\b", "maybe", "vpn",
     L("Old Sophos VPN client (Sophos Connect replaced it). VPN client, not antivirus. Remove only if work no longer uses it.",
       "Cliente VPN antigo da Sophos (o Sophos Connect substituiu). É VPN, não antivírus. Remova só se o trabalho não usa mais.")),
    (r"\bhyperx ngenuity\b|hyperxngenuity", "keep", "device", L("Headset software you use. Only kept out of startup.",
                                                                 "Software do headset que você usa. Só fica fora da inicialização.")),
    (r"\bonedrive\b", "keep", "app", L("Your work exports sync through OneDrive.", "Seus exports do trabalho sincronizam pelo OneDrive.")),
    (r"\b(nvidia|realtek|intel|microsoft visual c\+\+|\.net|windows sdk|battleye|easy ?anti-?cheat|faceit)\b", "keep", "system",
     L("Driver, runtime or anti-cheat. Keep.", "Driver, runtime ou anti-cheat. Mantenha.")),
    (r"^(clipchamp|maps|microsoft news|mixed reality portal|people|solitaire collection|microsoft solitaire collection)$|"
     r"clipchamp\.clipchamp|microsoft\.windowsmaps|microsoft\.bingnews|microsoft\.mixedreality\.portal|microsoft\.people|"
     r"microsoft\.microsoftsolitairecollection", "offer", "store",
     L("Preinstalled Store app. Safe to remove; it can be reinstalled from the Store.",
       "App da Loja pré-instalado. Pode remover; dá para reinstalar pela Loja.")),
]


def clean_program_verdict(name, publisher="", extra=""):
    """(verdict 'offer'|'keep'|'maybe'|None, kind, why L)."""
    text = " ".join(x for x in (name or "", publisher or "", extra or "") if x)
    if CLEAN_VPN_RX.search(text) and not re.search(r"\bsophos ssl vpn client\b", text, re.I):
        return "keep", "vpn", L("VPN client, not an antivirus. Likely needed for work.", "Cliente de VPN, não é antivírus. Provavelmente usado no trabalho.")
    for pat, verdict, kind, why in CLEAN_PROGRAM_RULES:
        if re.search(pat, text, re.I):
            return verdict, kind, why
    if CLEAN_AV_RX.search(text) and not re.search(r"vpn|connect|webadvisor", text, re.I):
        return "maybe", "av", L("Third-party antivirus. Keep only one antivirus (Windows Defender counts as one).",
                                "Antivírus de terceiros. Mantenha só um antivírus (o Windows Defender conta como um).")
    return None, None, None


def _clean_b1_verdict(v):
    return {"off": "offer", "keep": "keep", "maybe": "maybe"}.get(str(v or "").lower())


def clean_programs_list():
    progs, apps = [], []
    try:
        progs = programs_list() or []
    except NameError:
        raise ApiError(501, L("Programs probe not available in this build", "Leitura de programas indisponível nesta versão"))
    except Exception:
        log_exc("programs_list")
    try:
        apps = appx_list() or []
    except Exception:
        log_exc("appx_list")
    out = []
    for p in progs:
        v, kind, why = clean_program_verdict(p.get("name"), p.get("publisher"))
        if v is None and _clean_b1_verdict(p.get("verdict")):
            v, why = _clean_b1_verdict(p.get("verdict")), p.get("reason")
        hive = str(p.get("hive") or "").upper()
        out.append({"id": "p:%s" % p.get("id"), "type": "win32", "name": p.get("name"), "publisher": p.get("publisher"),
                    "version": p.get("version"), "size_mb": p.get("size_mb"), "installed": p.get("installed"),
                    "hive": hive or None, "verdict": v, "kind": kind, "why": why,
                    "can_uninstall": bool(p.get("uninstall_cmd")) and not p.get("no_remove"),
                    "elevated": hive.startswith("HKLM"),
                    "note": (L("Installed for your user only: its uninstaller is started WITHOUT Administrator rights.",
                               "Instalado só para o seu usuário: o desinstalador abre SEM direitos de Administrador.")
                             if hive and not hive.startswith("HKLM") else None)})
    for a in apps:
        aid = a.get("id") or a.get("full")
        nice = a.get("nice") or a.get("display") or a.get("name")
        v, kind, why = clean_program_verdict(nice, a.get("publisher"), "%s %s" % (a.get("name") or "", a.get("full") or ""))
        if v is None and _clean_b1_verdict(a.get("verdict")):
            v, why = _clean_b1_verdict(a.get("verdict")), a.get("reason")
        out.append({"id": "a:%s" % aid, "type": "appx", "name": nice, "package": a.get("name"), "version": a.get("version"),
                    "verdict": v, "kind": kind or "store", "why": why,
                    "can_uninstall": bool(aid) and a.get("removable", True) is not False, "elevated": False})
    order = {"offer": 0, "maybe": 1, None: 2, "keep": 3}
    out.sort(key=lambda r: (order.get(r["verdict"], 2), str(r.get("name") or "").lower()))
    return {"programs": out, "offer": sum(1 for r in out if r["verdict"] == "offer"),
            "vpn_note": L("VPN clients are not antivirus programs; VOLT never counts them as a second antivirus.",
                          "Clientes de VPN não são antivírus; o VOLT nunca os conta como segundo antivírus.")}


def _clean_uninstall_record(rec):
    logs = read_json(CLEAN_UNINSTALL_LOG, []) or []
    if not isinstance(logs, list):
        logs = []
    logs.append(rec)
    write_json(CLEAN_UNINSTALL_LOG, logs[-100:])


def _clean_still_listed(kind, raw_id):
    try:
        if kind == "appx":
            return any(a.get("id") == raw_id or a.get("full") == raw_id for a in (appx_list(force=True) or []))
        return any(p.get("id") == raw_id for p in (programs_list(force=True) or []))
    except Exception:
        return None


def _clean_uninstall_job(job, pid):
    """One uninstall (job in its own thread), only for an opaque id from the current list. The launch itself is B1's
    uninstall_program (no cmd.exe; HKLM elevated, HKCU unelevated) or remove_appx; VOLT then polls the program
    list until the entry is gone (read back), up to 30 minutes."""
    rows = [r for r in clean_programs_list()["programs"] if r["id"] == pid]
    if not rows:
        raise ApiError(404, L("Unknown program. Reload the list.", "Programa desconhecido. Recarregue a lista."))
    row = rows[0]
    if not row.get("can_uninstall"):
        raise ApiError(400, L("This program has no uninstaller registered.", "Este programa não tem desinstalador registrado."))
    raw_id = pid[2:]
    rec = {"when": now_iso(), "id": pid, "name": row.get("name"), "type": row["type"], "hive": row.get("hive"),
           "dry": DRY_RUN, "irreversible": True}
    job_progress(job, 5, Lf(L("Starting the uninstaller of %s", "Abrindo o desinstalador de %s"), row.get("name") or "?"))
    if row["type"] == "appx":
        res = remove_appx(raw_id) or {}
    else:
        res = uninstall_program(raw_id) or {}
    rec.update({"launched": bool(res.get("ok")), "method": res.get("method"), "elevated": res.get("elevated"),
                "command": anonymize_path(res.get("cmd") or "")})
    if not res.get("ok"):
        rec["status"] = "failed"
        rec["detail"] = res.get("error") or res.get("detail")
        _clean_uninstall_record(rec)
        return rec
    if res.get("simulated") or DRY_RUN:
        rec["status"] = "simulated"
        _clean_uninstall_record(rec)
        return rec
    kind = "appx" if row["type"] == "appx" else "win32"
    t0 = time.time()
    gone = not _clean_still_listed(kind, raw_id)
    while not gone and time.time() - t0 < 1800 and not job_cancelled(job):
        time.sleep(5.0 if time.time() - t0 < 120 else 15.0)
        job_progress(job, min(95, 10 + int((time.time() - t0) / 20)),
                     L("Waiting for the uninstaller to finish (follow its window)", "Esperando o desinstalador terminar (siga a janela dele)"))
        gone = _clean_still_listed(kind, raw_id) is False
    rec["status"] = "removed" if gone else ("cancelled" if job_cancelled(job) else "still_installed")
    rec["seconds"] = int(time.time() - t0)
    _clean_uninstall_record(rec)
    log("uninstall %s: %s (%s)" % (row.get("name"), rec["status"], rec.get("method")))
    return rec


# ---- games manager -----------------------------------------------------------------------------------------------

CLEAN_PREF_TEXT = {0: L("Let Windows decide", "Windows decide"), 1: L("Power saving (Intel)", "Economia de energia (Intel)"),
                   2: L("High performance (RTX)", "Alto desempenho (RTX)")}
CLEAN_GAME_ADVICE = {
    "730": L("CS2: NVIDIA Reflex On (not On + Boost) and fps_max %d for your %d Hz screen. CS2 uses raw mouse input, so "
             "Windows pointer settings do not matter. FACEIT needs Memory Integrity and Secure Boot on: VOLT keeps them.",
             "CS2: NVIDIA Reflex Ativado (não Ativado + Boost) e fps_max %d para sua tela de %d Hz. O CS2 usa entrada crua "
             "do mouse, então as configurações de ponteiro do Windows não importam. O FACEIT exige Integridade de Memória e "
             "Inicialização Segura ligadas: o VOLT as mantém."),
    "1422450": L("Deadlock: turn on Reflex if offered and cap at %d fps (%d Hz screen).",
                 "Deadlock: ligue o Reflex se houver e limite em %d fps (tela de %d Hz)."),
    "252950": L("Rocket League: cap the frame rate in-game at %d (%d Hz screen); Easy Anti-Cheat starts with it.",
                "Rocket League: limite o fps no jogo em %d (tela de %d Hz); o Easy Anti-Cheat inicia junto."),
    "202970": L("Black Ops II: t6mp.exe, t6zm.exe and t6sp.exe are separate games; all should be on the RTX. Cap %d fps (%d Hz).",
                "Black Ops II: t6mp.exe, t6zm.exe e t6sp.exe são jogos separados; todos devem ir para a RTX. Limite %d fps (%d Hz)."),
    "289070": L("Civilization VI: pin both CivilizationVI.exe and CivilizationVI_DX12.exe to the RTX. Cap %d fps (%d Hz) to save heat.",
                "Civilization VI: fixe CivilizationVI.exe e CivilizationVI_DX12.exe na RTX. Limite %d fps (%d Hz) para esquentar menos."),
    "244210": L("Assetto Corsa: acs.exe is the game binary (not the launcher). Cap %d fps (%d Hz).",
                "Assetto Corsa: acs.exe é o executável do jogo (não o launcher). Limite %d fps (%d Hz)."),
}


def clean_fps_cap(hz):
    """Reflex-style cap below the refresh rate: hz - hz^2/3600 (200 Hz -> 189, 165 Hz -> 157)."""
    try:
        hz = float(hz)
    except (TypeError, ValueError):
        return None
    if hz <= 0:
        return None
    return int(round(hz - hz * hz / 3600.0))


def _clean_primary_hz():
    try:
        ds = display_paths() or []
        prim = [d for d in ds if d.get("primary")] or ds
        if prim:
            return int(round(safe_float(prim[0].get("hz"), 0) or 0)) or None
    except Exception:
        pass
    return 200 if DEMO else None


def _clean_parse_pref(mapping):
    if not mapping:
        return None
    v = mapping.get("GpuPreference") if isinstance(mapping, dict) else None
    if v is None and isinstance(mapping, dict):
        for k, val in mapping.items():
            if str(k).lower() == "gpupreference":
                v = val
    iv = safe_int(v, None)
    if iv in (0, 1, 2):
        return iv
    return "custom" if v is not None else None


def clean_games_list():
    try:
        games = games_list() or []
    except NameError:
        raise ApiError(501, L("Game discovery not available in this build", "Detecção de jogos indisponível nesta versão"))
    hz = _clean_primary_hz()
    cap = clean_fps_cap(hz) if hz else None
    plan = []
    try:
        plan = adv_plan(scan_latest(), settings_get("profile", "competitive")) or []
    except Exception:
        plan = []
    out = []
    for g in games:
        exe = g.get("exe") or ""
        try:
            pref = _clean_parse_pref(gpu_pref_get(exe)) if exe else None
        except Exception:
            pref = None
        jr = _clean_journal_applied("gpu_pref", exe) if exe else []
        if DRY_RUN and jr:
            ov = jr[-1].get("after")
            pref = safe_int(ov, None) if ov is not None else None
        advice = []
        tmpl = CLEAN_GAME_ADVICE.get(str(g.get("appid") or ""))
        if tmpl and cap:
            advice.append(Lf(tmpl, cap, hz))
        if pref != 2:
            advice.append(L("Set this game to High performance so it always runs on the RTX 4060.",
                            "Coloque este jogo em Alto desempenho para rodar sempre na RTX 4060."))
        keys = [k.lower() for k in (str(g.get("id") or ""), os.path.basename(exe), str(g.get("appid") or "")) if k]
        for it in plan:
            ref = str(it.get("ref") or "").lower()
            if ref and any(k and k in ref for k in keys):
                advice.append(it.get("title") or it.get("why"))
        legacy = [e for e in jr if str(e.get("source")) == "legacy_v2"]
        out.append({"id": g.get("id"), "name": g.get("name"), "exe": exe, "source": g.get("source"), "appid": g.get("appid"),
                    "pref": pref, "pref_text": CLEAN_PREF_TEXT.get(pref) if isinstance(pref, int) else
                    (L("Custom (set in Windows), left alone", "Personalizado (definido no Windows), não mexo") if pref == "custom"
                     else L("Not set (Windows decides)", "Não definido (Windows decide)")),
                    "legacy_v2": bool(legacy), "changed_by_volt": bool(jr),
                    "advice": advice})
    out.sort(key=lambda r: str(r.get("name") or "").lower())
    return {"games": out, "hz": hz, "fps_cap": cap,
            "cap_note": (Lf(L("FPS cap for a %d Hz screen: %d (keeps G-SYNC / VRR active and latency low).",
                              "Limite de fps para tela de %d Hz: %d (mantém o G-SYNC / VRR ativo e a latência baixa)."), hz, cap)
                         if cap else None),
            "not_on_rtx": sum(1 for r in out if r["pref"] != 2)}


def clean_games_set_pref(game_id, pref, exe=None):
    games = clean_games_list()["games"]
    row = [g for g in games if (game_id and str(g.get("id")) == str(game_id)) or (not game_id and exe and g.get("exe") == exe)]
    if not row:
        raise ApiError(404, L("Unknown game. Reload the list.", "Jogo desconhecido. Recarregue a lista."))
    row = row[0]
    if str(pref).lower() in ("default", "none", "remove"):
        value = "default"
    else:
        value = safe_int(pref, None)
        if value not in (0, 1, 2):
            raise ApiError(400, L("Invalid preference (0, 1, 2 or default)", "Preferência inválida (0, 1, 2 ou default)"))
    if row["pref"] == value:
        return {"ok": True, "changed": False, "game": row}
    res = _clean_catalog_change("gpu_pref", row["exe"], value,
                                label_l=L("%s GPU preference: %s" % (row.get("name"), value),
                                          "%s preferência de GPU: %s" % (row.get("name"), value)))
    after = [g for g in clean_games_list()["games"] if g.get("exe") == row["exe"]]
    want = None if value == "default" else value
    ok = bool(res.get("ok")) and bool(after) and after[0]["pref"] == want
    return {"ok": ok, "changed": ok, "game": after[0] if after else row, "journal": res, "simulated": DRY_RUN,
            "message": _clean_result_message(dict(res, ok=ok))}


# ---- routes ------------------------------------------------------------------------------------------------------

def _clean_ids_param(req, key="ids"):
    v = (getattr(req, "body", None) or {}).get(key)
    if v is None:
        q = (getattr(req, "query", None) or {}).get(key)
        v = [x for x in str(q).split(",") if x] if q else None
    if v is not None and not isinstance(v, list):
        raise ApiError(400, L("ids must be a list", "ids deve ser uma lista"))
    return v


@route("GET", "/api/cleaner/items")
def api_cleaner_items(req):
    return {"items": clean_items(), "groups": CLEAN_GROUPS, "group_names": CLEAN_GROUP_NAMES,
            "defaults": CLEAN_DEFAULT_IDS, "last_analysis": _CLEAN_STATE.get("analysis"), "log": clean_log_entries(10)}


@route("GET", "/api/cleaner/analyze")
def api_cleaner_analyze(req):
    ids = _clean_ids_param(req)
    return job_submit("clean_analyze", L("Cleaner analysis", "Análise da limpeza"), clean_analyze, ids)


@route("POST", "/api/cleaner/analyze")
def api_cleaner_analyze_post(req):
    return api_cleaner_analyze(req)


@route("POST", "/api/cleaner/run")
def api_cleaner_run(req):
    ids = _clean_ids_param(req) or []
    bad = [i for i in ids if i not in CLEAN_BY_ID]
    if bad or not ids:
        raise ApiError(400, L("Unknown or empty cleaner selection", "Seleção de limpeza vazia ou desconhecida"), ",".join(bad))
    return job_submit("clean_run", L("Cleaning", "Limpeza"), clean_run, ids)


@route("GET", "/api/cleaner/log")
def api_cleaner_log(req):
    return {"log": clean_log_entries(50)}


@route("GET", "/api/disk")
def api_disk(req):
    root = (getattr(req, "query", None) or {}).get("root")
    if not root:
        return clean_disk_roots()
    with _CLEAN_LOCK:
        known = root in _CLEAN_STATE["disk_ids"]
    if not known:
        clean_disk_roots()
        with _CLEAN_LOCK:
            known = root in _CLEAN_STATE["disk_ids"]
    if not known:
        raise ApiError(404, L("Unknown folder id. Reload the disk page.", "Pasta desconhecida. Recarregue a página do disco."))
    return job_submit("disk_scan", L("Disk analysis", "Análise do disco"), clean_disk_scan, root, exclusive=False)


@route("GET", "/api/startup")
def api_startup(req):
    return clean_startup_list()


@route("POST", "/api/startup/set")
def api_startup_set(req):
    b = getattr(req, "body", None) or {}
    if "id" not in b or "enabled" not in b:
        raise ApiError(400, L("id and enabled are required", "id e enabled são obrigatórios"))
    return clean_startup_set(b["id"], bool(b["enabled"]))


@route("GET", "/api/services")
def api_services(req):
    return clean_services_list()


@route("POST", "/api/services/set")
def api_services_set(req):
    b = getattr(req, "body", None) or {}
    return clean_services_set(b.get("name"), b.get("start"))


@route("GET", "/api/programs")
def api_programs(req):
    return clean_programs_list()


@route("POST", "/api/programs/uninstall")
def api_programs_uninstall(req):
    b = getattr(req, "body", None) or {}
    pid = str(b.get("id") or "")
    if not pid.startswith(("p:", "a:")):
        raise ApiError(400, L("Invalid program id", "Id de programa inválido"))
    return job_submit("uninstall", L("Uninstall", "Desinstalar"), _clean_uninstall_job, pid, exclusive=False)


@route("GET", "/api/games")
def api_games(req):
    return clean_games_list()


@route("POST", "/api/games/gpu_pref")
def api_games_gpu_pref(req):
    b = getattr(req, "body", None) or {}
    if "pref" not in b or not (b.get("id") or b.get("exe")):
        raise ApiError(400, L("id and pref are required", "id e pref são obrigatórios"))
    return clean_games_set_pref(b.get("id"), b.get("pref"), exe=b.get("exe"))


