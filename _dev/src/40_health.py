# ===========================================================================
# MODULE 40_health.py
# ===========================================================================
# ---------------------------------------------------------------------------
# 40_health: health check catalog (S11), full scan orchestration, pillar score, verdict and top actions.
#
# Flow: health_full_scan(job, opts)
#   1. collect facts  (quick tier always; deep tier = event logs, longer background sample, sustained CPU load)
#      Windows: probes from 10/15/20 (called through _h_call so a missing or failing probe becomes UNKNOWN with a
#      reason instead of crashing the scan). Demo / Linux: _H_DEMO, his real laptop (v2 scan 2026-09-30).
#   2. evaluate      (pure: facts -> list of check results, every one with raw evidence)
#   3. score          (S11 section 2: pillars FPS 35, LAT 20, STB 25, MNT 10, CMP 10; caps; coverage)
#   4. verdict + top_actions (biggest lever first; gain labeled estimated vs measured; effort)
#   5. save scans/scan_<ts>.json + scans/latest.json + scans/history.json
# UNKNOWN never counts as a pass: it is left out of the pillar sums and lowers coverage.
# ---------------------------------------------------------------------------

# Reference values that age. ONE table, one date. Update together.
HEALTH_REF = {
    "date": "2026-10-31",
    "windows": {
        "26200": {"name": "25H2", "latest_b": 9711, "latest_b_date": "2026-10-13", "latest_b_kb": "KB5127648",
                  "latest_d": 9818, "latest_d_date": "2026-10-28", "latest_d_kb": "KB5127936",
                  "home_pro_end": "2027-10-12"},
        "26300": {"name": "26H2", "latest_b": 9818, "latest_b_date": "2026-10-28", "ga": "2026-09-29"},
        "26100": {"name": "24H2", "latest_b": 9725, "home_pro_end_of_updates": True},
        "28000": {"name": "26H1", "new_devices_only": True},
    },
    "nvidia": {
        "latest": "617.42", "latest_date": "2026-10-06",
        "hotfix": "617.70", "hotfix_date": "2026-10-14",
        "floor_r615": "616.56", "floor_r610": "610.88", "floor_r610_partial": "610.60",
        "bulletin": "NVIDIA Security Bulletin: GPU Display Driver, September 2026 (updated 2026-10-13)",
        "cves_geforce_windows": 68, "cves_high": 41,
        "release_dates": {"617.70": "2026-10-14", "617.42": "2026-10-06", "616.64": "2026-09-03",
                          "616.56": "2026-08-26", "610.47": "2026-05-26"},
        "url": "https://www.nvidia.com/en-us/geforce/drivers/",
    },
    "bios": {
        "8BA9": {"latest_known": "F.27", "dates": {"F.26": "2025-04-02"},
                 "url": "https://support.hp.com/us-en/drivers/omen-by-hp-16.1-inch-gaming-laptop-pc-16-wd0000/2101566660"},
    },
}

# CPU -> official max DDR5 speed (S11 Appendix C). Only the i7-13620H is verified on Intel ARK.
HEALTH_CPU_MAX_MEM = {
    "i7-13620H": (5200, True),
    "i5-13420H": (5200, False), "i5-13500H": (5200, False), "i5-13505H": (5200, False), "i5-13600H": (5200, False),
    "i7-13700H": (5200, False), "i7-13705H": (5200, False), "i7-13800H": (5200, False), "i9-13900H": (5200, False),
    "i9-13905H": (5200, False), "i5-13450HX": (4800, False), "i5-13500HX": (4800, False), "i7-13650HX": (4800, False),
    "i7-13700HX": (4800, False), "i7-13850HX": (5600, False), "i9-13900HX": (5600, False), "i9-13950HX": (5600, False),
    "i9-13980HX": (5600, False), "i5-14450HX": (4800, False), "i5-14500HX": (4800, False), "i7-14650HX": (5600, False),
    "i7-14700HX": (5600, False), "i9-14900HX": (5600, False), "Core 5 210H": (5200, False), "Core 7 240H": (5200, False),
}
HEALTH_RAM_PARTS_GB = {"M425R1GB4PB0": 8}   # part number prefix -> capacity (S11 RAM-2, R5 3.2)

HEALTH_SEV_ORDER = ["ok", "info", "minor", "major", "critical"]
HEALTH_SEV_FACTOR = {"ok": 0.0, "info": 0.0, "minor": 0.33, "major": 0.66, "critical": 1.0}
HEALTH_CONF_FACTOR = {"measured": 1.0, "inferred": 0.7}
HEALTH_SEV_STATUS = {"ok": "pass", "info": "info", "minor": "warn", "major": "fail", "critical": "fail",
                     "unknown": "skip", "na": "skip", "error": "error"}
HEALTH_SEV_LABEL = {
    "ok": L("OK", "OK"), "info": L("Info", "Info"), "minor": L("Minor", "Leve"), "major": L("Major", "Importante"),
    "critical": L("Critical", "Crítico"), "unknown": L("Not measured", "Não medido"),
    "na": L("Not applicable", "Não se aplica"), "error": L("Probe error", "Erro na leitura"),
}
HEALTH_PILLARS = [
    ("fps", 0.35, L("FPS (throughput)", "FPS (desempenho)")),
    ("lat", 0.20, L("Latency and smoothness", "Latência e fluidez")),
    ("stb", 0.25, L("Stability", "Estabilidade")),
    ("mnt", 0.10, L("Maintenance", "Manutenção")),
    ("cmp", 0.10, L("Security and anti-cheat", "Segurança e anti-cheat")),
]
HEALTH_BANDS = [(85, "excellent", L("Excellent", "Excelente")), (70, "good", L("Good", "Bom")),
                (50, "needs_work", L("Needs work", "Precisa de ajustes")), (0, "problem", L("Problem", "Problema"))]
HEALTH_EFFORT = {1: L("one click in VOLT", "um clique no VOLT"), 2: L("a few minutes in Windows", "alguns minutos no Windows"),
                 3: L("cable or BIOS", "cabo ou BIOS"), 4: L("purchase", "compra")}

# id -> (category, pillar, weight, title). Pillars and weights from S11 Appendix F.
HEALTH_META = {
    "RAM-1": ("memory", "fps", 4, L("RAM speed vs CPU limit", "Velocidade da RAM vs limite da CPU")),
    "RAM-2": ("memory", "fps", 5, L("Dual channel and flex mode", "Dual-channel e modo assimétrico")),
    "RAM-3": ("memory", "fps", 3, L("RAM capacity and use at idle", "Quantidade de RAM e uso em repouso")),
    "RAM-4": ("memory", "stb", 2, L("Mixed memory modules", "Pentes de memória diferentes")),
    "GPU-1": ("gpu", "fps", 6, L("GPU PCIe link under load", "Link PCIe da placa de vídeo sob carga")),
    "GPU-2": ("gpu", "fps", 3, L("Resizable BAR", "Resizable BAR")),
    "GPU-3": ("gpu", "fps", 8, L("Why the GPU lowers its clock", "Por que a GPU reduz o clock")),
    "GPU-4": ("gpu", "fps", 8, L("GPU power limit under load", "Limite de potência da GPU sob carga")),
    "GPU-5": ("gpu", "stb", 3, L("NVIDIA driver version and security", "Versão e segurança do driver NVIDIA")),
    "GPU-6": ("gpu", "fps", 8, L("Games set to the RTX", "Jogos configurados para a RTX")),
    "DSP-1": ("display", "lat", 9, L("Which chip drives each screen", "Qual chip desenha cada tela")),
    "DSP-2": ("display", "lat", 8, L("Refresh rate in use vs max", "Taxa de atualização em uso vs máxima")),
    "DSP-3": ("display", "lat", 0, L("HDR state", "Estado do HDR")),
    "DSP-4": ("display", "lat", 3, L("Variable refresh (VRR)", "Taxa variável (VRR)")),
    "WIN-1": ("windows", "mnt", 3, L("Windows build and patch level", "Versão e atualização do Windows")),
    "WIN-2": ("windows", "mnt", 3, L("Pending restart and uptime", "Reinício pendente e tempo ligado")),
    "WIN-4": ("windows", "lat", 2, L("Game Mode", "Modo de Jogo")),
    "WIN-5": ("windows", "lat", 2, L("Hardware-accelerated GPU scheduling", "Agendamento de GPU acelerado por hardware")),
    "WIN-6": ("windows", "lat", 2, L("Optimizations for windowed games", "Otimizações para jogos em janela")),
    "WIN-7": ("windows", "fps", 2, L("Game Bar background recording", "Gravação em segundo plano da Game Bar")),
    "WIN-8": ("windows", "cmp", 6, L("VBS and Memory Integrity (anti-cheat aware)", "VBS e Integridade de Memória (anti-cheat)")),
    "WIN-9": ("windows", "fps", 3, L("Virtual machines in the background", "Máquinas virtuais em segundo plano")),
    "PWR-1": ("power", "fps", 6, L("Power plan and power mode", "Plano e modo de energia")),
    "PWR-2": ("power", "fps", 10, L("Plugged in", "Na tomada")),
    "PWR-4": ("power", "fps", 7, L("CPU sustained clock under load", "Clock sustentado da CPU sob carga")),
    "PWR-5": ("power", "fps", 7, L("HP thermal profile (Performance)", "Perfil térmico da HP (Desempenho)")),
    "PWR-6": ("power", "fps", 0, L("ACPI thermal sensor", "Sensor térmico ACPI")),
    "STO-1": ("storage", "mnt", 4, L("Free space on the system SSD", "Espaço livre no SSD do sistema")),
    "STO-2": ("storage", "stb", 8, L("NVMe health, wear and temperature", "Saúde, desgaste e temperatura do NVMe")),
    "STO-3": ("storage", "mnt", 4, L("TRIM", "TRIM")),
    "BG-1": ("background", "mnt", 3, L("Programs at Windows startup", "Programas na inicialização do Windows")),
    "BG-2": ("background", "mnt", 2, L("Startup items you asked to keep off", "Itens que você pediu fora da inicialização")),
    "BG-3": ("background", "lat", 3, L("Background programs using CPU and RAM", "Programas em segundo plano usando CPU e RAM")),
    "SEC-1": ("security", "cmp", 4, L("Antivirus state", "Estado do antivírus")),
    "LEFT-1": ("security", "lat", 3, L("Old tweaks left behind", "Ajustes antigos esquecidos")),
    "FW-1": ("firmware", "mnt", 2, L("BIOS version", "Versão da BIOS")),
    "FW-2": ("firmware", "cmp", 6, L("Secure Boot", "Secure Boot")),
    "FW-3": ("firmware", "cmp", 6, L("TPM 2.0", "TPM 2.0")),
    "FW-5": ("firmware", "cmp", 3, L("Secure Boot 2023 certificates", "Certificados do Secure Boot 2023")),
    "EVT-1": ("events", "stb", 9, L("Hardware errors (WHEA)", "Erros de hardware (WHEA)")),
    "EVT-2": ("events", "stb", 8, L("Unexpected shutdowns and blue screens", "Desligamentos inesperados e telas azuis")),
    "EVT-3": ("events", "stb", 8, L("GPU driver resets", "Reinícios do driver de vídeo")),
    "EVT-4": ("events", "stb", 8, L("Disk and file system errors", "Erros de disco e sistema de arquivos")),
    "EVT-5": ("events", "stb", 4, L("Game crashes", "Travamentos de jogos")),
}

HEALTH_BLOCKLIST = [("epic", r"epicgameslauncher|epic games"), ("curseforge", r"curseforge"),
                    ("ngenuity", r"ngenuity"), ("teams", r"msteams|microsoft teams|^teams$")]
HEALTH_REASON_BITS = {0x1: "gpu_idle", 0x2: "app_clocks", 0x4: "sw_power_cap", 0x8: "hw_slowdown", 0x10: "sync_boost",
                      0x20: "sw_thermal", 0x40: "hw_thermal", 0x80: "hw_power_brake", 0x100: "display_clock"}
HEALTH_HP_PERF_IDS = ("hp_perf_mode", "hp_performance_mode", "hp_perf", "hp_thermal_performance", "omen_perf_mode")

# ---------------------------------------------------------------------------
# Demo facts: his laptop as measured by VOLT 2.0.0 on 2026-09-30 (fixtures/scan.json), plus DECISIONS section 0/7.
# Connector types were NOT recorded by v2, so DSP-1 stays "inferred" in the demo (as in S11 section 4).
# ---------------------------------------------------------------------------
_H_DEMO_GAMES = [("Assetto Corsa", "244210", "acs.exe"), ("BOMBANANA! Demo", "4747510", "BOMBANANA.exe"),
                 ("Call of Duty: Black Ops II", "202970", "t6mp.exe"),
                 ("Chained Together", "2567870", "ChainedTogether-Win64-Shipping.exe"),
                 ("Children of Morta", "330020", "ChildrenOfMorta.exe"), ("Counter-Strike 2", "730", "cs2.exe"),
                 ("Dale & Dawson Stationery Supplies", "2920570", "DDSS.exe"), ("Deadlock", "1422450", "deadlock.exe"),
                 ("Detroit: Become Human", "1222140", "DetroitBecomeHuman.exe"),
                 ("Lethal Company", "1966720", "Lethal Company.exe"), ("Liar's Bar", "3097560", "Liar's Bar.exe"),
                 ("MIMESIS", "2827200", "MIMESIS.exe"), ("PICO PARK", "1509960", "pico_park.exe"),
                 ("Pummel Party", "880940", "PummelParty.exe"), ("Rocket League", "252950", "RocketLeague.exe"),
                 ("Sid Meier's Civilization VI", "289070", "CivilizationVI_DX12.exe"),
                 ("Split Fiction", "2001120", "SplitFiction.exe")]
_H_DEMO_STARTUP = [  # (name, enabled, kind, exe)
    ("HPSEU_Host_Launcher", True, "run", r"C:\Program Files\HP\HP System Event Utility\Host Launcher\HpseuHostLauncher.exe"),
    ("OneDrive", True, "run", r"C:\Program Files\Microsoft OneDrive\OneDrive.exe"),
    ("Discord", False, "run", r"C:\Users\andre\AppData\Local\Discord\Update.exe"),
    ("LGHUB", True, "run", r"C:\Program Files\LGHUB\system_tray\lghub_system_tray.exe"),
    ("Steam", False, "run", r"C:\Program Files (x86)\Steam\steam.exe"),
    ("EpicGamesLauncher", False, "run", r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe"),
    ("Microsoft.Lists", True, "run", r"C:\Program Files\Microsoft OneDrive\26.168.0830.0006\OneDrive.Sync.Service.exe"),
    ("Sophos Connect", True, "run", r"C:\Program Files (x86)\Sophos\Connect\GUI\scgui.exe"),
    ("org.openvpn.client", True, "run", r"C:\Program Files (x86)\OpenVPN Connect\OpenVPNConnect.exe"),
    ("electron.app.CurseForge", False, "run", r"C:\Users\andre\AppData\Local\Programs\CurseForge Windows\CurseForge.exe"),
    ("Windscribe", True, "run", r"C:\Program Files\Windscribe\Windscribe.exe"),
    ("MicrosoftEdgeAutoLaunch", False, "run", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ("SecurityHealth", True, "run", r"C:\WINDOWS\system32\SecurityHealthSystray.exe"),
    ("RtkAudUService", True, "run", r"C:\WINDOWS\System32\DriverStore\FileRepository\realtekservice.inf_amd64\RtkAudUService64.exe"),
    ("openvpn-gui", True, "run", r"C:\Program Files (x86)\Sophos\Sophos SSL VPN Client\bin\openvpn-gui.exe"),
    ("Intel Graphics Software", True, "run", r"C:\Program Files\Intel\Intel Graphics Software\IntelGraphicsSoftware.exe"),
    ("X-VPN", False, "run", r"C:\Program Files\X-VPN\X-VPN.exe"),
    ("HyperXNGenuity", False, "uwp", ""), ("HPPCHardwareDiagnosticsWindows", True, "uwp", ""), ("myHP", True, "uwp", ""),
    ("GamingApp", False, "uwp", ""), ("WindowsTerminal", False, "uwp", ""), ("YourPhone", True, "uwp", ""),
    ("CrossDevice", True, "uwp", ""), ("MSTeams", False, "uwp", ""), ("SpotifyMusic", True, "uwp", ""),
]
_H_DEMO = {
    "hw": {"cpu": "13th Gen Intel(R) Core(TM) i7-13620H", "cpu_vendor": "Intel", "cores": 10, "threads": 16,
           "p_cores": 6, "e_cores": 4, "cpu_base_mhz": 2400, "cpu_max_mem_mts": 5200, "laptop": True,
           "model": "HP OMEN by HP Gaming Laptop 16-wd0xxx", "board": "8BA9", "bios": "F.26", "bios_date": "2025-04-02",
           "ram_gb": 39.7, "ram_mts": 5200, "ram_spd_mts": 5600, "ram_sticks": 2, "ram_dual_channel": True,
           "gpus": [{"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "vendor": "NVIDIA", "driver": "592.82",
                     "driver_date": "2026-06-02", "discrete": True, "vram_mb": 8188},
                    {"name": "Intel(R) UHD Graphics", "vendor": "Intel", "driver": None, "driver_date": None,
                     "discrete": False, "vram_mb": None}],
           "hybrid": True, "os_caption": "Microsoft Windows 11 Home", "os_build": "26200", "os_ubr": None,
           "displays": [], "anticheats": ["FACEIT", "BattlEye", "EasyAntiCheat"], "scanned_at": "2026-09-30T18:35:01"},
    "os": {"caption": "Microsoft Windows 11 Home", "build": "26200", "ubr": None, "display_version": "25H2",
           "edition": "Core"},
    "ram": {"total_gb": 39.7, "mts": 5200, "spd_mts": 5600, "count": 2, "used_pct": 54.9, "avail_gb": 17.9,
            "sticks": [{"cap_gb": 8, "cfg": 5200, "rated": 5600, "part": "M425R1GB4PB0-CWMOL",
                        "loc": "Controller0-ChannelA-DIMM0", "bank": "BANK 0", "type": 34},
                       {"cap_gb": None, "cfg": 5200, "rated": 5600, "part": None,
                        "loc": "Controller1-ChannelA-DIMM0", "bank": "BANK 0", "type": 34}]},
    "gpu": {"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "driver": "592.82", "driver_date": "2026-06-02",
            "vram_mb": 8188, "power_default_w": 80.0, "power_max_w": 120.0, "enforced_w": None,
            "pcie_gen_cur": 1, "pcie_gen_max": 4, "pcie_width_cur": 8, "pcie_width_max": 8, "bar1_mb": None,
            "nvpcf": None, "intel_driver": None, "intel_driver_date": None},
    "displays": [
        {"device": r"\\.\DISPLAY1", "name": "Generic PnP Monitor", "adapter": "Intel(R) UHD Graphics",
         "adapter_vendor": "Intel", "output_tech": None, "internal": None, "width": 1920, "height": 1080, "hz": 165,
         "max_hz": 165, "rates": [60, 165], "primary": False, "hdr_supported": None, "hdr_on": None},
        {"device": r"\\.\DISPLAY2", "name": "Generic PnP Monitor", "adapter": "Intel(R) UHD Graphics",
         "adapter_vendor": "Intel", "output_tech": None, "internal": None, "width": 1920, "height": 1080, "hz": 200,
         "max_hz": 200, "rates": [48, 59, 60, 75, 100, 120, 144, 165, 200], "primary": True,
         "hdr_supported": None, "hdr_on": None},
        {"device": r"\\.\DISPLAY5", "name": "Generic PnP Monitor", "adapter": "NVIDIA GeForce RTX 4060 Laptop GPU",
         "adapter_vendor": "NVIDIA", "output_tech": None, "internal": None, "width": 1920, "height": 1080, "hz": 59,
         "max_hz": 60, "rates": [59, 60], "primary": False, "hdr_supported": None, "hdr_on": None}],
    "anticheats": [{"id": "faceit", "name": "FACEIT", "kind": "kernel", "present": True, "needs_vbs": True,
                    "source": "declared"},
                   {"id": "battleye", "name": "BattlEye", "kind": "kernel", "present": True, "needs_vbs": False},
                   {"id": "eac", "name": "EasyAntiCheat", "kind": "kernel", "present": True, "needs_vbs": False}],
    "vbs": {"vbs_running": True, "vbs_status": 2, "hvci": True, "secure_boot": None, "tpm": None,
            "uefica2023_status": None},
    "power": {"scheme_guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "scheme_name": "Balanced",
              "overlay": "best_performance", "on_ac": True, "battery_pct": 100, "has_battery": True,
              "proc_max_ac": None, "boost_ac": None},
    "reg": {"game_mode": [False, None], "hags": [False, None], "dx_global": [False, None],
            "hist_capture": [False, None]},
    "reboot": [], "uptime_days": 1.0,
    "storage": {"system": "C", "trim": True, "hibernate_enabled": True, "hibernate_type": "full",
                "hiberfil_bytes": 17051308032, "recycle_bytes": 44959665360,
                "drives": [{"letter": "C", "total": 1022779977728, "free": 127516180480, "fstype": "NTFS",
                            "media": "SSD", "bus": "NVMe", "model": "KBG50ZNV1T02 KIOXIA", "health": "Healthy",
                            "temp_c": None, "wear_pct": None, "read_errors": None}]},
    "background": {"cpu_total": 30.1, "seconds": 3,
                   "top_cpu": [{"name": "OneDrive.exe", "pid": 16592, "cpu": 5.6, "mem_mb": 771},
                               {"name": "OfficeClickToRun.exe", "pid": 35416, "cpu": 5.6, "mem_mb": 96},
                               {"name": "svchost.exe", "pid": 6328, "cpu": 5.5, "mem_mb": 64},
                               {"name": "OneDrive.Sync.Service.exe", "pid": 4284, "cpu": 3.4, "mem_mb": 850},
                               {"name": "IntelGraphicsSoftware.exe", "pid": 19544, "cpu": 0.6, "mem_mb": 42},
                               {"name": "MsMpEng.exe", "pid": 6756, "cpu": 0.4, "mem_mb": 461}],
                   "top_mem": [{"name": "MemCompression", "pid": 3884, "cpu": 0.0, "mem_mb": 924},
                               {"name": "OneDrive.Sync.Service.exe", "pid": 4284, "cpu": 3.4, "mem_mb": 850},
                               {"name": "vmmem", "pid": 8136, "cpu": 0.0, "mem_mb": 772},
                               {"name": "OneDrive.exe", "pid": 16592, "cpu": 5.6, "mem_mb": 771},
                               {"name": "msedge.exe", "pid": 27824, "cpu": 0.0, "mem_mb": 765},
                               {"name": "Discord.exe", "pid": 10896, "cpu": 0.0, "mem_mb": 737}]},
    "services": {"DiagTrack": {"name": "DiagTrack", "display": "Connected User Experiences and Telemetry",
                               "exists": True, "start": "automatic", "status": "running", "pid": 6328},
                 "HpTouchpointAnalyticsService": {"name": "HpTouchpointAnalyticsService",
                                                  "display": "HP Insights Analytics", "exists": True,
                                                  "start": "automatic", "status": "running", "pid": 4044}},
    "av": [{"name": "Windows Defender", "enabled": True, "uptodate": True, "defender": True}],
    "leftovers": [{"id": k, "found": False, "value": None, "default": None} for k in (
        "bcd_useplatformclock", "bcd_disabledynamictick", "bcd_useplatformtick", "bcd_tscsyncpolicy",
        "SystemResponsiveness", "NetworkThrottlingIndex", "Win32PrioritySeparation", "FeatureSettingsOverride",
        "OverlayTestMode", "DisableOverlays", "SysMain_disabled", "GlobalTimerResolutionRequests")],
    "perf": {"cpu_util": 30.5, "cpu_eff_mhz": 1785, "perf_limit_pct": 100.0, "dpc_pct": 1.07, "irq_pct": 1.07},
    "load": {"cpu": {"early_mhz": 3384.09, "late_mhz": 2431.09, "early_all_mhz": 3320.64, "late_all_mhz": 2399.27,
                     "limit_pct_avg": 100.0, "seconds": 60, "step_s": 45, "source": "v2 combo stress",
                     "when": "2026-09-30T18:36:00"},
             "gpu": {"power_avg": 52.91, "power_max": 55.5, "util_avg": 95.96, "temp_max": 69.0,
                     "reasons_pct": {"sw_power_cap": 0, "sw_thermal": 0, "hw_slowdown": 0, "hw_thermal": 0,
                                     "hw_power_brake": 0}, "pcie_gen": None, "pcie_width": None,
                     "renderer": "NVIDIA GeForce RTX 4060 Laptop GPU/PCIe/SSE2", "seconds": 60,
                     "source": "v2 combo stress (light OpenGL shader)", "when": "2026-09-30T18:36:00"},
             "tz_static": True, "tz_c": 27.9},
    "conn": None, "events": None,
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _h_call(name, *args, **kwargs):
    """Call a function from another module by name. -> (ok, value, error_text). Never raises."""
    fn = globals().get(name)
    if not callable(fn):
        return False, None, "probe %s() not available in this build" % name
    try:
        return True, fn(*args, **kwargs), ""
    except Exception as e:
        log("health: %s() failed: %s" % (name, e), level="warn")
        return False, None, "%s() failed: %s" % (name, e)


def _h_get(f, section, name, *args, **kwargs):
    """Collect one probe into facts, recording the reason when it fails."""
    ok, val, err = _h_call(name, *args, **kwargs)
    if not ok:
        f.setdefault("errors", []).append({"section": section, "error": err})
    return val if ok else None


def _h_num(v):
    return safe_float(v, None)


def _h_ver_tuple(v):
    m = re.match(r"^\s*(\d+)\.(\d+)", str(v or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _h_days_since(iso_date, today=None):
    try:
        d = datetime.strptime(str(iso_date)[:10], "%Y-%m-%d")
        t = today or datetime.now()
        return (t - d).days
    except Exception:
        return None


def _h_gib(n):
    try:
        return float(n) / (1024.0 ** 3)
    except (TypeError, ValueError):
        return None


def _h_compact(obj, limit=400):
    try:
        s = json.dumps(obj, ensure_ascii=False, default=str, sort_keys=True)
    except Exception:
        s = str(obj)
    return s if len(s) <= limit else s[:limit] + "..."


def _h_fix(kind, ref, label, url=None, effort=1):
    return {"kind": kind, "ref": ref, "label": label, "url": url, "effort": effort,
            "effort_label": HEALTH_EFFORT.get(effort, L("")), "linked": None}


def _h_gain(param, low, high, metric, p=1.0, source="", note=None, unit="%"):
    return {"param": param, "low": low, "high": high, "unit": unit, "metric": metric, "p": p, "basis": "estimated",
            "source": source, "note": note}


def _h_res(cid, sev, value=None, expected=None, detail=None, evidence=None, raw=None, conf="measured", fix=None,
           gain=None, reason=None, weight=None, pillar=None, more_fixes=None, urgency=None, no_top=False):
    cat, pil, w, title = HEALTH_META[cid]
    if weight is not None:
        w = weight
    if pillar is not None:
        pil = pillar
    if sev in ("unknown", "na", "error"):
        conf = None
    raw = raw if raw is not None else {}
    if not evidence:
        evidence = L("Raw values: %s" % _h_compact(raw), "Valores lidos: %s" % _h_compact(raw))
    if detail is None:
        detail = reason or L("")
    factor = HEALTH_SEV_FACTOR.get(sev, 0.0) * HEALTH_CONF_FACTOR.get(conf, 0.0)
    return {"id": cid, "cat": cat, "title": title, "status": HEALTH_SEV_STATUS.get(sev, "skip"), "severity": sev,
            "severity_label": HEALTH_SEV_LABEL.get(sev), "pillar": pil, "weight": w, "confidence": conf,
            "value": value, "expected": expected, "detail": detail, "evidence": evidence, "raw": raw,
            "impact": round(w * factor, 1), "fix": fix, "more_fixes": more_fixes or [], "gain": gain,
            "unknown_reason": reason if sev in ("unknown", "error") else None, "urgency": urgency, "no_top": no_top}


def _h_unknown(cid, reason, raw=None, fix=None, weight=None, pillar=None):
    return _h_res(cid, "unknown", detail=reason, raw=raw or {}, reason=reason, fix=fix, weight=weight, pillar=pillar,
                  evidence=L("Not measured: %s" % reason["en"], "Não medido: %s" % reason["pt"]))


def _h_reg(hive, path, name):
    """Direct registry read (no change). -> [exists, value]; exists None when unreadable."""
    if not IS_WIN or winreg is None:
        return [None, None]
    roots = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}
    try:
        with winreg.OpenKey(roots[hive], path, 0, winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
            v, _t = winreg.QueryValueEx(k, name)
            return [True, v]
    except FileNotFoundError:
        return [False, None]
    except OSError as e:
        return [None, str(e)]


class _HShQueryRbInfo(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1           # shellapi.h packs this struct to 1 byte on 32-bit only
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def health_recycle_bin_bytes():
    """Total Recycle Bin size on all drives (SHQueryRecycleBinW). None when unavailable. Read only."""
    if DEMO or not IS_WIN:
        return _H_DEMO["storage"]["recycle_bytes"]
    try:
        info = _HShQueryRbInfo()
        info.cbSize = ctypes.sizeof(_HShQueryRbInfo)
        # private WinDLL instance: argtypes on the shared ctypes.windll.shell32 object would leak into 55_cleaner,
        # which passes its own struct type to the same function (ctypes.ArgumentError there)
        fn = ctypes.WinDLL("shell32").SHQueryRecycleBinW
        fn.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        fn.restype = ctypes.c_int32
        hr = fn(None, ctypes.byref(info))
        if hr != 0:
            log("health: SHQueryRecycleBinW hr=0x%08x" % (hr & 0xFFFFFFFF), level="warn")
            return None
        return int(info.i64Size)
    except Exception as e:
        log("health: recycle bin size failed: %s" % e, level="warn")
        return None


def health_decode_reasons(hexstr):
    """nvidia-smi clocks_event_reasons.active (hex) -> list of reason names."""
    try:
        v = int(str(hexstr), 16)
    except (TypeError, ValueError):
        return []
    return [n for b, n in sorted(HEALTH_REASON_BITS.items()) if v & b]


# ---------------------------------------------------------------------------
# Pure judgments used by several checks (unit tested)
# ---------------------------------------------------------------------------

def health_cpu_model(cpu_name):
    s = str(cpu_name or "")
    m = re.search(r"\b(i[3579]-1[234]\d{3}[A-Z]{0,2})\b", s, re.I)
    if m:
        return m.group(1)[:3].lower() + m.group(1)[3:].upper()
    m = re.search(r"Core(?:\(TM\))?\s+(Ultra\s+)?([579])\s+(\d{3}[A-Z]{0,2})", s, re.I)
    if m:
        return "Core %s%s %s" % ("Ultra " if m.group(1) else "", m.group(2), m.group(3).upper())
    return None


def health_cpu_max_mem(cpu_name, hint=None):
    """-> (max_mts or None, verified bool, model). The verified table wins; else a hint from 10_platform."""
    model = health_cpu_model(cpu_name)
    if model and model in HEALTH_CPU_MAX_MEM:
        mts, ver = HEALTH_CPU_MAX_MEM[model]
        return mts, ver, model
    if hint:
        return int(hint), False, model
    return None, False, model


def health_ram_eval(cpu_name, cfg_mts, spd_mts, sticks=None, total_gb=None, count=None, cpu_max_hint=None):
    """RAM-1 speed + RAM-2 channel judgment. RAM at the CPU's official max is OK even when the modules are rated higher."""
    cpu_max, verified, model = health_cpu_max_mem(cpu_name, cpu_max_hint)
    cfg = _h_num(cfg_mts)
    spd = _h_num(spd_mts)
    out = {"cpu_model": model, "cpu_max": cpu_max, "cpu_max_verified": verified, "cfg": cfg, "spd": spd}
    # speed
    if cfg is None:
        out.update(speed_sev="unknown", speed_conf=None)
    elif cpu_max:
        if cfg >= cpu_max * 0.98:
            out.update(speed_sev="ok", speed_conf="measured" if verified else "inferred")
        elif spd and cfg >= spd * 0.98:
            out.update(speed_sev="minor", speed_conf="measured")
        else:
            out.update(speed_sev="major", speed_conf="measured" if verified else "inferred")
    elif spd:
        out.update(speed_sev="ok" if cfg >= spd * 0.98 else "minor", speed_conf="inferred")
    else:
        out.update(speed_sev="unknown", speed_conf=None)
    # channels
    sticks = [dict(s) for s in (sticks or [])]
    n = len(sticks) or (safe_int(count, 0) or 0)
    total = _h_num(total_gb)
    inferred = False
    for s in sticks:
        if not s.get("cap_gb") and s.get("part"):
            for pre, gb in HEALTH_RAM_PARTS_GB.items():
                if str(s["part"]).upper().startswith(pre):
                    s["cap_gb"] = gb
    known = [s for s in sticks if s.get("cap_gb")]
    if sticks and len(known) == len(sticks) - 1 and total:
        installed = float(round(total / 8.0 + 0.49) * 8) if total > 8 else total
        rest = installed - sum(float(s["cap_gb"]) for s in known)
        if rest > 0:
            for s in sticks:
                if not s.get("cap_gb"):
                    s["cap_gb"] = rest
                    s["cap_inferred"] = True
            inferred = True
    caps_known = all(s.get("cap_gb") for s in sticks) and bool(sticks)
    if caps_known:
        groups = collections.OrderedDict()
        for i, s in enumerate(sticks):
            loc = "%s %s" % (s.get("loc") or "", s.get("bank") or "")
            m = re.search(r"Controller\s*(\d+).*?Channel\s*([A-H])", loc, re.I)
            key = ("C%s%s" % (m.group(1), m.group(2).upper())) if m else ("slot%d" % i)
            groups[key] = groups.get(key, 0.0) + float(s["cap_gb"])
        caps = sorted(groups.values())
        total_inst = sum(caps)
        soldered = any(safe_int(s.get("type"), 0) in (30, 35) for s in sticks)
        dual = len(caps) >= 2 or soldered
        inter = (2 * caps[0]) if (dual and not soldered) else (total_inst if soldered else 0.0)
        single = total_inst - inter
        share = round(100.0 * single / total_inst, 1) if total_inst else None
        out.update(channels=len(caps), dual=dual, symmetric=len(set(caps)) == 1, dual_gb=round(inter, 1),
                   single_gb=round(single, 1), single_share_pct=share, installed_gb=round(total_inst, 1),
                   soldered=soldered, caps_gb=[float(s["cap_gb"]) for s in sticks], caps_inferred=inferred)
        if soldered:
            out.update(chan_sev="na", chan_conf=None, chan_weight=5)
        elif not dual:
            out.update(chan_sev="critical", chan_conf="measured", chan_weight=9)
        elif len(set(caps)) == 1:
            out.update(chan_sev="ok", chan_conf="measured", chan_weight=5)
        else:
            out.update(chan_sev="minor" if share <= 60.0 else "major", chan_conf="inferred" if inferred else "measured",
                       chan_weight=5)
    elif n == 1:
        out.update(channels=1, dual=False, chan_sev="critical", chan_conf="measured", chan_weight=9)
    elif n >= 2 and total:
        half = round(total / 2.0)
        if half in (4, 8, 12, 16, 24, 32, 48, 64):
            out.update(dual=True, chan_sev="ok", chan_conf="inferred", chan_weight=5)
        else:
            out.update(dual=True, symmetric=False, chan_sev="minor", chan_conf="inferred", chan_weight=5)
    else:
        out.update(chan_sev="unknown", chan_conf=None, chan_weight=5)
    return out


def health_nv_from_winver(winver):
    """Windows DriverVersion 32.0.15.9282 -> '592.82' (last digit of the 3rd group + the 4th group)."""
    parts = str(winver or "").split(".")
    if len(parts) != 4:
        return None
    digits = parts[2][-1:] + parts[3].zfill(4)
    if not digits.isdigit() or len(digits) != 5:
        return None
    return "%s.%s" % (digits[:3], digits[3:])


def health_nv_driver_eval(version, today=None, inf_date=None):
    """NVIDIA GeForce Windows driver judgment: version + branch + security floor (S3 4.2/4.4), not INF age."""
    ref = HEALTH_REF["nvidia"]
    v = _h_ver_tuple(version)
    if not v:
        return {"sev": "unknown", "version": version}
    branch = "R%d" % (v[0] // 5 * 5)
    f615, f610, f610p = (_h_ver_tuple(ref["floor_r615"]), _h_ver_tuple(ref["floor_r610"]),
                         _h_ver_tuple(ref["floor_r610_partial"]))
    if v >= f615:
        patched = "yes"
    elif f610 <= v < (615, 0):
        patched = "yes"
    elif f610p <= v < f610:
        patched = "partial"
    else:
        patched = "no"
    latest = _h_ver_tuple(ref["latest"])
    rel = ref["release_dates"].get("%d.%02d" % v)
    age = _h_days_since(rel, today) if rel else None
    age_basis = "release" if rel else None
    if age is None and inf_date:
        age, age_basis = _h_days_since(inf_date, today), "inf_date"
    newer = sorted(k for k in ref["release_dates"] if _h_ver_tuple(k) > v and k != ref["hotfix"])
    if patched == "no":
        sev = "major"
    elif patched == "partial":
        sev = "minor"
    elif age is not None and age > 90 and v < latest:
        sev = "minor"
    elif v < latest:
        sev = "info"
    else:
        sev = "ok"
    latest_age = _h_days_since(ref["latest_date"], today)
    return {"sev": sev, "version": "%d.%02d" % v, "branch": branch, "patched": patched, "latest": ref["latest"],
            "latest_date": ref["latest_date"], "behind": len(newer), "age_days": age, "age_basis": age_basis,
            "latest_is_fresh": latest_age is not None and latest_age < 7, "floor": "%s (R615) or %s (R610)" % (
                ref["floor_r615"], ref["floor_r610"])}


def _h_tech(r):
    """Connector type as an int (DISPLAYCONFIG / WmiMonitorConnectionParams code) or None."""
    t = r.get("output_tech_code")
    if t is None:
        t = r.get("output_tech")
    if isinstance(t, bool):
        return None
    if isinstance(t, (int, float)):
        return int(t)
    if isinstance(t, str) and t.strip().lstrip("-").isdigit():
        return int(t.strip())
    return None


def health_routing(rows, hw=None):
    """DSP-1 core: which chip drives the gaming screen + plain-language advice (DECISIONS 0 and 7, S2 1.2/1.3)."""
    rows = [dict(r) for r in (rows or []) if r]
    hw = hw or {}
    if not rows:
        return {"case": "no_data"}
    def vendor(r):
        s = ("%s %s" % (r.get("adapter_vendor") or "", r.get("adapter") or "")).lower()
        return "NVIDIA" if ("nvidia" in s or "10de" in s) else "AMD" if ("amd" in s or "radeon" in s) else \
            "Intel" if ("intel" in s or "8086" in s) else "?"
    for r in rows:
        r["_v"] = vendor(r)
        tech = _h_tech(r)
        r["_tech"] = tech
        if r.get("internal") is None and tech is not None:
            r["internal"] = tech in (6, 11, 13, 0x80000000, -2147483648)
    have_dgpu = any(r["_v"] in ("NVIDIA", "AMD") for r in rows) or any(
        g.get("discrete") for g in (hw.get("gpus") or []))
    connector_known = any(r["_tech"] is not None for r in rows)
    internal_guessed = False
    if not any(r.get("internal") for r in rows) and not connector_known and hw.get("laptop", True):
        cands = [r for r in rows if r["_v"] == "Intel" and (r.get("max_hz") or 0) >= 120]
        if cands:
            guess = min(cands, key=lambda r: len(r.get("rates") or [0] * 99))
            if len(guess.get("rates") or []) <= 3:
                guess["internal"] = True
                internal_guessed = True
    fast = max(rows, key=lambda r: ((r.get("max_hz") or r.get("hz") or 0), 1 if r.get("primary") else 0))
    internal = next((r for r in rows if r.get("internal")), None)
    mux = "unknown" if not internal else ("discrete" if internal["_v"] in ("NVIDIA", "AMD") else "hybrid")
    hz = int(fast.get("max_hz") or fast.get("hz") or 0)
    ext_dgpu = [r for r in rows if r["_v"] in ("NVIDIA", "AMD") and not r.get("internal") and r is not fast]
    board = str(hw.get("board") or "")
    model = str(hw.get("model") or "")
    omen_wd = "8BA9" in board.upper() or "16-wd0" in model.lower()
    out = {"gaming_device": fast.get("device"), "gaming_hz": hz, "gaming_vendor": fast["_v"],
           "gaming_internal": bool(fast.get("internal")), "gaming_tech": fast["_tech"],
           "internal_device": internal.get("device") if internal else None, "mux": mux,
           "connector_known": fast["_tech"] is not None, "internal_guessed": internal_guessed,
           "have_dgpu": have_dgpu, "omen_16_wd": omen_wd, "steps": []}
    if not have_dgpu:
        out["case"] = "no_dgpu"
        return out
    if fast["_v"] in ("NVIDIA", "AMD"):
        out["case"] = "ok"
        out["advice"] = L("Your %d Hz screen is drawn directly by the RTX. Nothing to change." % hz,
                          "Sua tela de %d Hz é desenhada direto pela RTX. Nada a mudar." % hz)
        return out
    other = ext_dgpu[0] if ext_dgpu else None
    other_hz = int((other or {}).get("max_hz") or (other or {}).get("hz") or 0)
    seems_en = "is" if out["connector_known"] else "appears to be"
    seems_pt = "está" if out["connector_known"] else "parece estar"
    if fast.get("internal"):
        out["case"] = "internal_on_igpu"
        out["advice"] = L(
            "The laptop screen (%d Hz) is drawn by the Intel chip (Hybrid mode). Games still render on the RTX, but every "
            "frame is copied through the Intel chip. Discrete mode (the MUX switch, set in the BIOS with F10 at power on) "
            "removes that copy. It needs a restart, and a screen on the USB-C port may go dark in Discrete mode." % hz,
            "A tela do notebook (%d Hz) é desenhada pelo chip da Intel (modo Híbrido). Os jogos continuam sendo "
            "renderizados na RTX, mas cada quadro passa pelo chip da Intel. O modo Discreto (chave MUX, na BIOS com F10 "
            "ao ligar) tira essa cópia. Precisa reiniciar, e uma tela ligada na USB-C pode ficar sem imagem no modo "
            "Discreto." % hz)
        out["steps"] = [L("Restart and press F10 to open the BIOS.", "Reinicie e aperte F10 para abrir a BIOS."),
                        L("Look under Configuration for a Graphics or Display mode option and pick Discrete.",
                          "Procure em Configuration uma opção de modo gráfico e escolha Discrete (Discreto)."),
                        L("Save, restart, run a VOLT scan: the laptop screen should show the RTX.",
                          "Salve, reinicie e rode a verificação do VOLT: a tela do notebook deve aparecer na RTX.")]
    elif fast["_tech"] == 5:
        out["case"] = "hdmi_on_igpu"
        out["advice"] = L(
            "Your %d Hz monitor is on HDMI, and on this laptop the HDMI port goes through the Intel chip. Check if "
            "another video port (USB-C or DisplayPort) is wired to the RTX, or use Discrete mode (BIOS, restart)." % hz,
            "Seu monitor de %d Hz está no HDMI, e neste notebook a porta HDMI passa pelo chip da Intel. Veja se outra "
            "porta de vídeo (USB-C ou DisplayPort) é ligada à RTX, ou use o modo Discreto (BIOS, reiniciar)." % hz)
    elif other:
        out["case"] = "swap_cables"
        out["advice"] = L(
            "Your %d Hz monitor %s plugged into the USB-C port, which is wired to the Intel chip, so every frame the RTX "
            "draws is copied through the Intel chip first. The HDMI port is wired to the RTX (your %d Hz screen there "
            "proves it). Swap the two cables: %d Hz monitor on HDMI, %d Hz screen on USB-C. No restart needed."
            % (hz, seems_en, other_hz, hz, other_hz),
            "Seu monitor de %d Hz %s ligado na porta USB-C, que é ligada ao chip da Intel, então cada quadro que a RTX "
            "desenha passa antes pelo chip da Intel. A porta HDMI é ligada à RTX (a tela de %d Hz que está nela prova "
            "isso). Troque os dois cabos: monitor de %d Hz no HDMI, tela de %d Hz na USB-C. Não precisa reiniciar."
            % (hz, seems_pt, other_hz, hz, other_hz))
    else:
        out["case"] = "move_to_hdmi"
        where_en = "this laptop's HDMI port, which is wired to the RTX" if omen_wd else \
            "the laptop's HDMI port, which on most gaming laptops is wired to the RTX"
        where_pt = "na porta HDMI deste notebook, que é ligada à RTX" if omen_wd else \
            "na porta HDMI do notebook, que na maioria dos notebooks gamer é ligada à RTX"
        out["advice"] = L("Your %d Hz monitor %s on a port wired to the Intel chip. Plug it into %s. No restart needed."
                          % (hz, seems_en, where_en),
                          "Seu monitor de %d Hz %s numa porta ligada ao chip da Intel. Ligue ele %s. Não precisa "
                          "reiniciar." % (hz, seems_pt, where_pt))
    if out["case"] in ("swap_cables", "move_to_hdmi"):
        out["steps"] = [
            L("Move the %d Hz monitor's cable to the HDMI port (use an HDMI 2.0 or 2.1 cable)." % hz,
              "Passe o cabo do monitor de %d Hz para a porta HDMI (cabo HDMI 2.0 ou 2.1)." % hz),
            L("In Windows Settings > System > Display > Advanced display, check that %d Hz is still selectable. Some "
              "monitors limit their HDMI input to 144 or 165 Hz." % hz,
              "Em Configurações > Sistema > Vídeo > Vídeo avançado, confira se %d Hz continua disponível. Alguns "
              "monitores limitam a entrada HDMI a 144 ou 165 Hz." % hz),
            L("Run a VOLT scan again: the %d Hz screen should now show the RTX as its adapter." % hz,
              "Rode a verificação do VOLT de novo: a tela de %d Hz deve aparecer na RTX." % hz)]
    if internal and not fast.get("internal") and mux == "hybrid":
        out["internal_note"] = L("The laptop screen is on the Intel chip (Hybrid mode). That only matters if you game on "
                                 "the laptop screen; then Discrete mode in the BIOS fixes it.",
                                 "A tela do notebook está no chip da Intel (modo Híbrido). Isso só importa se você "
                                 "jogar na tela do notebook; aí o modo Discreto na BIOS resolve.")
    return out


def health_score(checks):
    """S11 section 2.2: pillar = 100 * (1 - sum(w*sev*conf)/sum(w)) over measured checks; total = weighted mean of
    pillars with data; caps (critical in STB -> 49, any other critical -> 69); coverage = measured / applicable weight."""
    acc = dict((p, [0.0, 0.0]) for p, _w, _l in HEALTH_PILLARS)
    worst, crit_stb, tot_w, meas_w = "ok", False, 0.0, 0.0
    counts = dict((k, 0) for k in list(HEALTH_SEV_ORDER) + ["unknown", "na", "error"])
    for r in checks:
        sev = r.get("severity")
        counts[sev] = counts.get(sev, 0) + 1
        if sev == "na":
            continue
        w = float(r.get("weight") or 0)
        tot_w += w
        if sev not in HEALTH_SEV_FACTOR or r.get("confidence") not in HEALTH_CONF_FACTOR:
            continue
        meas_w += w
        a = acc.get(r.get("pillar"))
        if a is None:
            continue
        a[1] += w
        a[0] += w * HEALTH_SEV_FACTOR[sev] * HEALTH_CONF_FACTOR[r["confidence"]]
        if HEALTH_SEV_ORDER.index(sev) > HEALTH_SEV_ORDER.index(worst):
            worst = sev
        if sev == "critical" and r.get("pillar") == "stb":
            crit_stb = True
    by_cat = {}
    for p, (lost, w) in acc.items():
        by_cat[p] = int(round(100.0 * (1.0 - lost / w))) if w else None
    ws = sum(pw for p, pw, _l in HEALTH_PILLARS if by_cat.get(p) is not None)
    raw_total = (sum(by_cat[p] * pw for p, pw, _l in HEALTH_PILLARS if by_cat.get(p) is not None) / ws) if ws else None
    cap = 49 if crit_stb else (69 if worst == "critical" else None)
    total = None if raw_total is None else int(round(min(raw_total, cap) if cap else raw_total))
    band = next((b for b in HEALTH_BANDS if total is not None and total >= b[0]), None)
    return {"total": total, "raw_total": None if raw_total is None else round(raw_total, 1), "by_cat": by_cat,
            "capped_at": cap if (cap is not None and raw_total is not None and raw_total > cap) else None,
            "cap_rule": ("critical_stability" if crit_stb else "critical") if cap else None,
            "coverage_pct": int(round(100.0 * meas_w / tot_w)) if tot_w else None,
            "measured_weight": round(meas_w, 1), "applicable_weight": round(tot_w, 1),
            "band": band[1] if band else None, "band_label": band[2] if band else L("No data", "Sem dados"),
            "worst": worst, "counts": counts,
            "pillars": [{"id": p, "weight_pct": int(pw * 100), "label": lbl, "score": by_cat.get(p)}
                        for p, pw, lbl in HEALTH_PILLARS]}


# ---------------------------------------------------------------------------
# Fact collection
# ---------------------------------------------------------------------------

_H_PS_QUICK = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$o = [ordered]@{ errors = @() }
try { $o.ram = @(Get-CimInstance Win32_PhysicalMemory | ForEach-Object { [ordered]@{ cap = [int64]$_.Capacity;
  cfg = [int]$_.ConfiguredClockSpeed; rated = [int]$_.Speed; part = ("" + $_.PartNumber).Trim();
  bank = "" + $_.BankLabel; loc = "" + $_.DeviceLocator; type = [int]$_.SMBIOSMemoryType } }) } catch { $o.errors += ("ram: " + $_.Exception.Message) }
try { $o.video = @(Get-CimInstance Win32_VideoController | ForEach-Object { [ordered]@{ name = "" + $_.Name;
  ver = "" + $_.DriverVersion; date = $(if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } else { $null });
  pnp = "" + $_.PNPDeviceID } }) } catch { $o.errors += ("video: " + $_.Exception.Message) }
try { $b = Get-CimInstance Win32_BIOS; $o.bios = [ordered]@{ ver = "" + $b.SMBIOSBIOSVersion;
  date = $(if ($b.ReleaseDate) { $b.ReleaseDate.ToString('yyyy-MM-dd') } else { $null }) } } catch { $o.errors += ("bios: " + $_.Exception.Message) }
try { $o.nvpcf = @(Get-PnpDevice -PresentOnly | Where-Object { (($_.HardwareID -join ' ') -match 'NVDA0820') -or ("" + $_.FriendlyName -match 'Platform Controllers') } |
  ForEach-Object { [ordered]@{ name = "" + $_.FriendlyName; status = "" + $_.Status } }) } catch { $o.errors += ("nvpcf: " + $_.Exception.Message) }
try { $o.conn = @(Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorConnectionParams | ForEach-Object { [ordered]@{
  inst = "" + $_.InstanceName; tech = [int64]$_.VideoOutputTechnology; active = [bool]$_.Active } }) } catch { $o.errors += ("conn: " + $_.Exception.Message) }
$o | ConvertTo-Json -Depth 5 -Compress
"""


def _h_collect_demo(f, deep):
    d = copy.deepcopy(_H_DEMO)
    f.update(d)
    f["games"] = [{"id": "steam:%s" % a, "name": n, "exe": "C:\\Games\\%s" % e, "source": "Steam", "appid": a,
                   "gpu_pref": None} for n, a, e in _H_DEMO_GAMES]
    f["startup"] = [{"id": "demo:%d" % i, "name": n, "enabled": en, "kind": k, "exe": e, "command": e}
                    for i, (n, en, k, e) in enumerate(_H_DEMO_STARTUP)]
    f["hw"]["displays"] = d["displays"]
    if deep:
        f["events"] = _h_get(f, "events", "event_signals", days=30)


def _h_collect_probes(f, job, deep):
    hw = _h_get(f, "hw", "hw_detect") or {}
    f["hw"] = hw
    job_progress(job, 8, L("Reading Windows and hardware", "Lendo Windows e hardware"))
    f["os"] = _h_get(f, "os", "os_info") or {"caption": hw.get("os_caption"), "build": hw.get("os_build"),
                                              "ubr": hw.get("os_ubr")}
    extra = _h_get(f, "ps_quick", "ps_json", _H_PS_QUICK, timeout=60) if IS_WIN and not DEMO else None
    extra = extra if isinstance(extra, dict) else {}
    for e in extra.get("errors") or []:
        f.setdefault("errors", []).append({"section": "ps_quick", "error": str(e)})
    # RAM
    sticks = []
    for s in extra.get("ram") or []:
        cap = _h_num(s.get("cap"))
        sticks.append({"cap_gb": round(cap / 2 ** 30, 1) if cap else None, "cfg": s.get("cfg"), "rated": s.get("rated"),
                       "part": s.get("part"), "loc": s.get("loc"), "bank": s.get("bank"), "type": s.get("type")})
    if not sticks and isinstance(hw.get("ram_sticks"), list):
        for s in hw["ram_sticks"]:
            if isinstance(s, dict):
                cap = s.get("cap_gb") or s.get("capacity_gb") or (_h_num(s.get("capacity") or s.get("cap")) or 0) / 2 ** 30
                sticks.append({"cap_gb": round(cap, 1) if cap else None, "cfg": s.get("cfg") or s.get("speed"),
                               "rated": s.get("rated"), "part": s.get("part"), "loc": s.get("loc") or s.get("locator"),
                               "bank": s.get("bank"), "type": s.get("type")})
    f["ram"] = {"total_gb": hw.get("ram_gb"), "mts": hw.get("ram_mts"), "spd_mts": hw.get("ram_spd_mts"),
                "count": hw.get("ram_sticks") if isinstance(hw.get("ram_sticks"), int) else len(sticks) or None,
                "sticks": sticks, "used_pct": None, "avail_gb": None}
    if HAVE_PSUTIL:
        try:
            vm = psutil.virtual_memory()
            f["ram"].update(used_pct=vm.percent, avail_gb=round(vm.available / 2 ** 30, 1))
        except Exception:
            pass
    # GPU
    job_progress(job, 16, L("Reading the GPU (nvidia-smi)", "Lendo a GPU (nvidia-smi)"))
    gi = _h_get(f, "gpu", "gpu_info") or {}
    g = dict(gi)
    g.setdefault("name", next((x.get("name") for x in hw.get("gpus") or [] if x.get("discrete")), None))
    for v in extra.get("video") or []:
        nm = str(v.get("name") or "")
        if "nvidia" in nm.lower():
            g.setdefault("win_driver_version", v.get("ver"))
            g["driver_date"] = g.get("driver_date") or v.get("date")
            if not g.get("driver"):
                g["driver"] = health_nv_from_winver(v.get("ver"))
        elif "intel" in nm.lower():
            g["intel_driver"], g["intel_driver_date"] = v.get("ver"), v.get("date")
    if "nvpcf" in extra:
        g["nvpcf"] = [x for x in extra.get("nvpcf") or []]
    f["gpu"] = g
    # displays + connectors
    job_progress(job, 24, L("Reading screens and connectors", "Lendo telas e conectores"))
    f["displays"] = _h_get(f, "displays", "display_paths") or hw.get("displays") or []
    f["conn"] = extra.get("conn")
    ra = _h_call("routing_advice", f["displays"])
    if ra[0] and ra[1]:
        f["b1_routing_advice"] = ra[1]
    # security / anti-cheat
    f["anticheats"] = _h_get(f, "anticheat", "detect_anticheat")
    declared = settings_get("declared_anticheats", []) or []
    for name in declared:
        if f["anticheats"] is None:
            f["anticheats"] = []
        if not any(str(a.get("name", "")).lower() == str(name).lower() for a in f["anticheats"]):
            f["anticheats"].append({"id": str(name).lower(), "name": name, "present": True,
                                    "needs_vbs": str(name).lower() in ("faceit", "vanguard"), "source": "declared"})
    f["vbs"] = _h_get(f, "vbs", "vbs_state") or {}
    # power
    job_progress(job, 32, L("Reading power settings", "Lendo configurações de energia"))
    scheme = _h_get(f, "power", "power_active_scheme")
    names = _h_get(f, "power", "power_schemes") or []
    ov = _h_get(f, "power", "power_overlay_get") or {}
    src = _h_get(f, "power", "power_source") or {}
    sub = "54533251-82be-4824-96c1-47b60b740d00"
    f["power"] = {"scheme_guid": scheme, "scheme_name": next((s.get("name") for s in names if s.get("guid") == scheme), None),
                  "overlay": ov.get("key"), "on_ac": src.get("on_ac"), "battery_pct": src.get("battery_pct"),
                  "has_battery": src.get("has_battery"),
                  "proc_max_ac": _h_get(f, "power", "power_read_index", scheme, sub, "bc5038f7-23e0-4960-96da-33abaf5935ec", ac=True) if scheme else None,
                  "boost_ac": _h_get(f, "power", "power_read_index", scheme, sub, "be337238-0d82-4146-a960-4f3749d470c7", ac=True) if scheme else None}
    # registry toggles (tri-state)
    f["reg"] = {"game_mode": _h_reg("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled"),
                "hags": _h_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode"),
                "dx_global": _h_reg("HKCU", r"Software\Microsoft\DirectX\UserGpuPreferences", "DirectXUserGlobalSettings"),
                "hist_capture": _h_reg("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "HistoricalCaptureEnabled")}
    f["reboot"] = _h_get(f, "reboot", "reboot_pending")
    f["uptime_days"] = _h_get(f, "uptime", "uptime_days")
    # storage
    job_progress(job, 42, L("Reading storage", "Lendo armazenamento"))
    hib = _h_get(f, "storage", "hibernate_info") or {}
    sysd = (os.environ.get("SystemDrive") or "C:").rstrip(":\\")
    f["storage"] = {"system": sysd, "drives": _h_get(f, "storage", "drives_info") or [],
                    "trim": _h_get(f, "storage", "trim_enabled"), "hibernate_enabled": hib.get("enabled"),
                    "hibernate_type": hib.get("type"), "hiberfil_bytes": hib.get("size"),
                    "recycle_bytes": health_recycle_bin_bytes()}
    # games, startup, background, services
    job_progress(job, 52, L("Reading games, startup and background", "Lendo jogos, inicialização e segundo plano"))
    games = _h_get(f, "games", "games_list") or []
    for gm in games:
        pref = _h_call("gpu_pref_get", gm.get("exe"))
        gm["gpu_pref"] = (pref[1] or {}).get("GpuPreference") if pref[0] and isinstance(pref[1], dict) else None
    f["games"] = games
    f["startup"] = _h_get(f, "startup", "startup_entries") or []
    secs = 10 if deep else 3
    bg = _h_get(f, "background", "background_snapshot", seconds=secs) or {}
    bg["seconds"] = secs
    f["background"] = bg
    if f["ram"].get("used_pct") is None and bg.get("ram_pct") is not None:
        f["ram"].update(used_pct=bg.get("ram_pct"), avail_gb=bg.get("ram_avail_gb"))
    if not f["ram"].get("total_gb") and bg.get("ram_total_gb"):
        f["ram"]["total_gb"] = bg.get("ram_total_gb")
    f["services"] = {}
    for svc in ("DiagTrack", "HpTouchpointAnalyticsService", "ClickToRunSvc", "OneDrive Updater Service"):
        info = _h_get(f, "services", "service_info", svc)
        if info and info.get("exists"):
            f["services"][svc] = info
    f["av"] = _h_get(f, "av", "av_products")
    f["leftovers"] = _h_get(f, "leftovers", "leftovers_scan")
    job_progress(job, 62, L("Sampling CPU limits at idle", "Medindo limites da CPU em repouso"))
    f["perf"] = _h_get(f, "perf", "perf_snapshot", seconds=2) or {}
    f["load"] = health_load_facts()
    if deep:
        job_progress(job, 66, L("Reading 30 days of event logs", "Lendo 30 dias de logs de eventos"))
        f["events"] = _h_get(f, "events", "event_signals", days=30)


def health_collect(job, opts):
    """Facts for the evaluation. Never raises; failures land in facts['errors'] with the reason."""
    opts = opts or {}
    deep = bool(opts.get("deep"))
    src = opts.get("source") or "auto"
    demo = (src == "demo") or (src == "auto" and (DEMO or not IS_WIN))
    f = {"tier": "deep" if deep else "quick", "source": "demo" if demo else "probes", "errors": [],
         "collected_at": now_iso(), "admin": bool(globals().get("ADMIN"))}
    try:
        if demo:
            _h_collect_demo(f, deep)
        else:
            _h_collect_probes(f, job, deep)
    except Exception as e:
        log_exc("health_collect")
        f["errors"].append({"section": "collect", "error": str(e)})
    load_s = safe_int(opts.get("cpu_load_s"), 60 if deep else 0) or 0
    if deep and load_s > 0 and not job_cancelled(job):
        res = health_cpu_sustain(job, load_s, simulate=demo)
        if res and res.get("early_mhz"):
            f.setdefault("load", {})["cpu"] = res
    try:
        f["catalog_states"] = dict((i.get("id"), "on" if (i.get("state_simple") == "on" or i.get("state") in (
            "on", "at_target")) else (i.get("state_simple") or i.get("state"))) for i in (_h_call("cat_items")[1] or [])
            if isinstance(i, dict))
    except Exception:
        f["catalog_states"] = {}
    return f


# ---------------------------------------------------------------------------
# Load facts (sustained CPU clock, GPU power under load). Written by the deep scan, and by B4 stress/captures via
# health_note_load(kind, summary). Read by PWR-4, GPU-1, GPU-3, GPU-4.
# ---------------------------------------------------------------------------

def _h_load_path():
    return os.path.join(PATHS["scans"], "load_facts.json")


def health_note_load(kind, summary):
    """Store a load measurement. kind "cpu": {early_mhz, late_mhz, limit_pct_avg, seconds, source}; kind "gpu":
    {power_avg, power_max, util_avg, temp_max, reasons_pct:{sw_power_cap, sw_thermal, hw_slowdown, hw_thermal,
    hw_power_brake}, enforced_w, default_w, pcie_gen, pcie_width, renderer, seconds, source}. v2 stress summary keys
    (cpu_eff_p_mhz_early, gpu_power_avg, gpu_power_cap_pct, ...) are accepted too."""
    if kind not in ("cpu", "gpu") or not isinstance(summary, dict):
        return False
    s = dict(summary)
    if kind == "cpu" and "early_mhz" not in s:
        s = {"early_mhz": s.get("cpu_eff_p_mhz_early") or s.get("cpu_eff_mhz_early"),
             "late_mhz": s.get("cpu_eff_p_mhz_late") or s.get("cpu_eff_mhz_late"),
             "limit_pct_avg": s.get("cpu_limit_pct_avg"), "seconds": s.get("seconds"), "source": s.get("source")}
    if kind == "gpu" and "power_avg" not in s:
        s = {"power_avg": s.get("gpu_power_avg"), "power_max": s.get("gpu_power_max"), "util_avg": s.get("gpu_util_avg"),
             "temp_max": s.get("gpu_temp_max"), "reasons_pct": {"sw_power_cap": s.get("gpu_power_cap_pct"),
                                                               "sw_thermal": s.get("gpu_thermal_pct"),
                                                               "hw_slowdown": s.get("gpu_hw_slow_pct")},
             "seconds": s.get("seconds"), "source": s.get("source")}
    s.setdefault("when", now_iso())
    data = read_json(_h_load_path(), {}) or {}
    data[kind] = s
    write_json(_h_load_path(), data)
    return True


def health_load_facts():
    data = read_json(_h_load_path(), {}) or {}
    out = {}
    for k in ("cpu", "gpu"):
        v = data.get(k)
        if isinstance(v, dict):
            age = _h_days_since(v.get("when"))
            if age is None or age <= 30:
                out[k] = v
    if "tz_static" in data:
        out["tz_static"] = data["tz_static"]
    return out


def health_cpu_sustain(job, seconds=60, simulate=None):
    """All-core load (hashlib releases the GIL) while sampling the effective P-core clock. Read-only measurement.
    -> {early_mhz, late_mhz, ratio, samples, ...}. Simulated from his v2 data in demo / on Linux."""
    simulate = (DEMO or not IS_WIN) if simulate is None else simulate
    if simulate:
        r = dict(_H_DEMO["load"]["cpu"])
        r.update(simulated=True, source="demo (his v2 stress 2026-09-30)", ratio=round(r["late_mhz"] / r["early_mhz"], 3))
        return r
    stop = threading.Event()
    buf = os.urandom(1 << 22)

    def burn():
        while not stop.is_set():
            hashlib.sha256(buf).digest()
    threads = [threading.Thread(target=burn, name="volt-health-load", daemon=True) for _ in range(os.cpu_count() or 4)]
    samples = []
    t0 = time.time()
    for t in threads:
        t.start()
    try:
        while time.time() - t0 < seconds and not job_cancelled(job):
            ok, snap, _err = _h_call("perf_snapshot", seconds=2)
            if ok and isinstance(snap, dict):
                samples.append({"t": round(time.time() - t0, 1),
                                "mhz": snap.get("cpu_eff_mhz_p") or snap.get("cpu_eff_mhz"),
                                "limit": snap.get("perf_limit_pct"), "util": snap.get("cpu_util")})
            else:
                time.sleep(2.0)
            job_progress(job, 66 + int(24 * min(1.0, (time.time() - t0) / float(seconds))),
                         L("Sustained CPU load test (%d s)" % seconds, "Teste de carga sustentada da CPU (%d s)" % seconds))
    finally:
        stop.set()
    early = [s["mhz"] for s in samples if s["mhz"] and 2 <= s["t"] <= 12]
    late = [s["mhz"] for s in samples if s["mhz"] and s["t"] >= seconds - 15]
    lim = [s["limit"] for s in samples if s.get("limit") is not None]
    if not early or not late:
        return {"error": "no effective clock samples", "samples": samples}
    res = {"early_mhz": round(statistics.mean(early), 1), "late_mhz": round(statistics.mean(late), 1),
           "limit_pct_avg": round(statistics.mean(lim), 1) if lim else None, "seconds": seconds,
           "source": "VOLT deep scan (hashlib all-core load)", "when": now_iso(), "samples": samples}
    res["ratio"] = round(res["late_mhz"] / res["early_mhz"], 3) if res["early_mhz"] else None
    drops = [s["t"] for a, s in zip(samples, samples[1:]) if a["mhz"] and s["mhz"] and s["mhz"] < a["mhz"] * 0.88]
    res["step_s"] = drops[0] if drops else None
    health_note_load("cpu", res)
    return res


# ---------------------------------------------------------------------------
# Checks. Each function takes (facts, ctx) and returns a list of results. ctx: catalog index + resolved ids.
# ---------------------------------------------------------------------------

def _hc_memory(f, c):
    hw = f.get("hw") or {}
    r = f.get("ram") or {}
    ev = health_ram_eval(hw.get("cpu"), r.get("mts") or hw.get("ram_mts"), r.get("spd_mts") or hw.get("ram_spd_mts"),
                         r.get("sticks"), r.get("total_gb") or hw.get("ram_gb"), r.get("count") or hw.get("ram_sticks"),
                         hw.get("cpu_max_mem_mts"))
    raw = {"cpu": hw.get("cpu"), "eval": ev, "sticks": r.get("sticks")}
    out = []
    pair = _h_fix("guide", "ram_pair", L("Matched pair of DDR5 SODIMMs (purchase)", "Par igual de pentes DDR5 SODIMM (compra)"),
                  effort=4)
    # RAM-1
    cfg, spd, mx = ev.get("cfg"), ev.get("spd"), ev.get("cpu_max")
    src_en = "Intel ARK" if ev.get("cpu_max_verified") else "VOLT table, not verified"
    src_pt = "Intel ARK" if ev.get("cpu_max_verified") else "tabela do VOLT, não verificada"
    evid = L("Configured speed %s MT/s, module rating (SPD) %s MT/s, CPU official max %s MT/s (%s)." % (
        cfg and int(cfg), spd and int(spd), mx, src_en), "Velocidade configurada %s MT/s, especificação dos pentes "
        "(SPD) %s MT/s, máximo oficial da CPU %s MT/s (%s)." % (cfg and int(cfg), spd and int(spd), mx, src_pt))
    sev = ev.get("speed_sev")
    if sev == "unknown":
        out.append(_h_unknown("RAM-1", L("memory speed was not readable", "a velocidade da memória não foi lida"), raw))
    elif sev == "ok":
        out.append(_h_res("RAM-1", "ok", value="%d MT/s" % cfg, expected=">= %s MT/s" % (mx or spd), raw=raw,
                          conf=ev.get("speed_conf"), evidence=evid, detail=L(
                              "Your RAM runs at %d MT/s, the most this CPU officially supports. The modules are rated "
                              "higher, but the CPU is the ceiling, so there is nothing to gain here (and no XMP to turn on)."
                              % cfg, "Sua RAM roda a %d MT/s, o máximo oficial desta CPU. Os pentes suportam mais, mas a CPU "
                              "é o limite, então não há ganho aqui (e não existe XMP para ligar)." % cfg)))
    else:
        out.append(_h_res("RAM-1", sev, value="%d MT/s" % cfg, expected=">= %s MT/s" % (mx or spd), raw=raw,
                          conf=ev.get("speed_conf"), evidence=evid, fix=pair, detail=L(
                              "Your RAM runs at %d MT/s, below what this CPU supports (%s MT/s)." % (cfg, mx),
                              "Sua RAM roda a %d MT/s, abaixo do que esta CPU suporta (%s MT/s)." % (cfg, mx)),
                          gain=_h_gain(L("avg FPS in CPU-bound games", "FPS médio em jogos limitados pela CPU"), 0, 5,
                                       "avg_fps", p=0.8, source="S11 RAM-1")))
    # RAM-2
    sev = ev.get("chan_sev")
    caps = ev.get("caps_gb") or []
    if sev == "unknown":
        out.append(_h_unknown("RAM-2", L("per-stick capacity was not readable", "a capacidade de cada pente não foi lida"), raw))
    elif sev == "na":
        out.append(_h_res("RAM-2", "na", raw=raw, detail=L("Soldered LPDDR memory: channel layout is fixed.",
                                                            "Memória LPDDR soldada: o layout de canais é fixo.")))
    else:
        caps_txt = " + ".join("%g GB" % x for x in caps) if caps else "%s sticks" % r.get("count")
        inf_en = " (second stick inferred: total minus the known 8 GB part)" if ev.get("caps_inferred") else ""
        inf_pt = " (segundo pente deduzido: total menos o pente de 8 GB conhecido)" if ev.get("caps_inferred") else ""
        evid2 = L("Sticks: %s%s. Dual channel: %g GB, single channel: %g GB." % (
            caps_txt, inf_en, ev.get("dual_gb") or 0, ev.get("single_gb") or 0), "Pentes: %s%s. Dual-channel: %g GB, "
            "single-channel: %g GB." % (caps_txt, inf_pt, ev.get("dual_gb") or 0, ev.get("single_gb") or 0))
        if sev == "ok":
            det = L("Two equal sticks: all memory runs in dual channel.", "Dois pentes iguais: toda a memória roda em dual-channel.")
            out.append(_h_res("RAM-2", "ok", value=caps_txt, expected=L("2 equal sticks", "2 pentes iguais"), raw=raw,
                              conf=ev.get("chan_conf"), evidence=evid2, detail=det, weight=ev.get("chan_weight")))
        elif sev == "critical":
            out.append(_h_res("RAM-2", "critical", value=caps_txt, expected=L("2 sticks", "2 pentes"), raw=raw,
                              conf=ev.get("chan_conf"), evidence=evid2, weight=9, fix=pair, detail=L(
                                  "Only one memory channel is in use. That halves memory bandwidth: a second stick of the "
                                  "same size is the fix.", "Só um canal de memória está em uso. Isso corta a banda de "
                                  "memória pela metade: um segundo pente do mesmo tamanho resolve."),
                              gain=_h_gain(L("avg FPS in CPU-bound games", "FPS médio em jogos limitados pela CPU"), 10, 25,
                                           "avg_fps", p=0.9, source="S11 RAM-2")))
        elif ev.get("dual_gb") is None:
            out.append(_h_res("RAM-2", sev, value=caps_txt, expected=L("2 equal sticks", "2 pentes iguais"), raw=raw,
                              conf="inferred", evidence=L("Total %s GB on %s sticks; per-stick sizes not read." % (
                                  r.get("total_gb") or hw.get("ram_gb"), r.get("count") or hw.get("ram_sticks")),
                                  "Total %s GB em %s pentes; tamanho de cada pente não lido." % (
                                  r.get("total_gb") or hw.get("ram_gb"), r.get("count") or hw.get("ram_sticks"))),
                              weight=ev.get("chan_weight"), fix=pair, detail=L(
                                  "That total cannot be two equal sticks, so the sticks have different sizes and part of "
                                  "the memory runs in single channel (Intel flex mode).",
                                  "Esse total não fecha com dois pentes iguais, então os pentes têm tamanhos diferentes e "
                                  "parte da memória roda em single-channel (modo flex da Intel)."),
                              gain=_h_gain(L("avg FPS in CPU-bound games such as CS2", "FPS médio em jogos limitados pela "
                                             "CPU, como CS2"), 0, 5, "avg_fps", p=0.8, source="S11 RAM-2")))
        else:
            share = ev.get("single_share_pct")
            out.append(_h_res("RAM-2", sev, value=caps_txt, expected=L("2 equal sticks", "2 pentes iguais"), raw=raw,
                              conf=ev.get("chan_conf"), evidence=evid2, weight=ev.get("chan_weight"), fix=pair, detail=L(
                                  "Your sticks have different sizes. Intel's flex mode runs only %s GB in dual channel; the "
                                  "other %s GB (%s%%) runs single channel, and Windows can put game memory there. Worth "
                                  "fixing only if you buy RAM anyway: a matched pair (DDR5-5600 runs at 5200 here)."
                                  % ("%g" % ev.get("dual_gb"), "%g" % ev.get("single_gb"), "%g" % share),
                                  "Seus pentes têm tamanhos diferentes. O modo flex da Intel roda só %s GB em dual-channel; "
                                  "os outros %s GB (%s%%) rodam em single-channel, e o Windows pode colocar memória do jogo "
                                  "ali. Só vale corrigir se for comprar RAM: um par igual (DDR5-5600 roda a 5200 aqui)."
                                  % ("%g" % ev.get("dual_gb"), "%g" % ev.get("single_gb"), "%g" % share)),
                              gain=_h_gain(L("avg FPS in CPU-bound games such as CS2", "FPS médio em jogos limitados pela "
                                             "CPU, como CS2"), 0, 5, "avg_fps", p=0.95, source="S11 RAM-2, R5 3.2")))
    # RAM-3
    tot, used = _h_num(r.get("total_gb") or hw.get("ram_gb")), _h_num(r.get("used_pct"))
    raw3 = {"total_gb": tot, "used_pct": used, "avail_gb": r.get("avail_gb")}
    if tot is None:
        out.append(_h_unknown("RAM-3", L("total memory not readable", "memória total não foi lida"), raw3))
    else:
        sev = "ok" if tot >= 15.5 else ("major" if tot >= 7.5 else "critical")
        if used is not None and sev == "ok":
            sev = "major" if used >= 80 else ("minor" if used >= 60 else "ok")
        out.append(_h_res("RAM-3", sev, value="%.1f GB, %s%% used" % (tot, used if used is not None else "?"),
                          expected=L(">= 16 GB, under 60% used at idle", ">= 16 GB, menos de 60% em uso em repouso"),
                          raw=raw3, conf="measured" if used is not None else "inferred", evidence=L(
                              "Total %.1f GB, in use %s%%, free %s GB." % (tot, used, r.get("avail_gb")),
                              "Total %.1f GB, em uso %s%%, livre %s GB." % (tot, used, r.get("avail_gb"))),
                          detail=L("Plenty of RAM." if sev == "ok" else "Memory is tight before a game even starts; see "
                                   "the background programs check.", "RAM de sobra." if sev == "ok" else "A memória já "
                                   "está apertada antes do jogo abrir; veja o item de programas em segundo plano."),
                          fix=None if sev == "ok" else _h_fix("fix", "startup", L("Trim background programs",
                                                                                  "Reduzir programas em segundo plano"), effort=1)))
    # RAM-4
    parts = [s.get("part") for s in (r.get("sticks") or [])]
    rated = set(s.get("rated") for s in (r.get("sticks") or []) if s.get("rated"))
    if len(parts) < 2:
        out.append(_h_res("RAM-4", "na" if len(parts) == 1 else "unknown", raw={"parts": parts},
                          reason=None if len(parts) == 1 else L("module list not readable", "lista de pentes não foi lida"),
                          detail=L("Single module.", "Um só pente.") if len(parts) == 1 else None))
    else:
        same = len(set(parts)) == 1 and None not in parts
        sev = "ok" if same else ("minor" if len(rated) > 1 else "info")
        out.append(_h_res("RAM-4", sev, value=parts, raw={"parts": parts, "rated": sorted(rated)},
                          conf="measured" if None not in parts else "inferred", evidence=L(
                              "Part numbers: %s; ratings: %s MT/s." % (", ".join(str(p) for p in parts), sorted(rated)),
                              "Modelos: %s; especificação: %s MT/s." % (", ".join(str(p) for p in parts), sorted(rated))),
                          detail=L("Identical modules." if same else "The two modules are different models. Usually fine; "
                                   "it only matters together with memory errors.", "Pentes idênticos." if same else
                                   "Os dois pentes são modelos diferentes. Normalmente tudo bem; só importa se houver erros "
                                   "de memória.")))
    return out


def _hc_gpu(f, c):
    g = f.get("gpu") or {}
    load = (f.get("load") or {}).get("gpu") or {}
    out = []
    test_fix = _h_fix("tool", "stress:gpu", L("Run the GPU stress test or capture a game", "Rode o teste de estresse da "
                                               "GPU ou capture um jogo"), effort=1)
    if not g.get("name") and not g.get("driver"):
        for cid in ("GPU-1", "GPU-2", "GPU-3", "GPU-4", "GPU-5"):
            out.append(_h_res(cid, "na", raw={}, detail=L("No NVIDIA GPU found.", "Nenhuma GPU NVIDIA encontrada.")))
        return out
    # GPU-1 PCIe under load
    util = _h_num(load.get("util_avg"))
    pg, pw = load.get("pcie_gen"), load.get("pcie_width")
    raw1 = {"idle": {"gen": g.get("pcie_gen_cur"), "gen_max": g.get("pcie_gen_max"), "width": g.get("pcie_width_cur"),
                     "width_max": g.get("pcie_width_max")}, "load": {"gen": pg, "width": pw, "util_avg": util}}
    if pg is None or pw is None or (util or 0) < 80:
        out.append(_h_unknown("GPU-1", L("the link drops to Gen1 at idle by design; it is judged only under GPU load",
                                         "o link cai para Gen1 em repouso de propósito; só é julgado com a GPU em carga"),
                              raw1, fix=test_fix))
    else:
        gm, wm = g.get("pcie_gen_max"), g.get("pcie_width_max")
        sev = "ok"
        if wm and pw < wm:
            sev = "critical" if pw <= 2 else "major"
        elif gm and pg < gm:
            sev = "major"
        out.append(_h_res("GPU-1", sev, value="Gen%s x%s" % (pg, pw), expected="Gen%s x%s" % (gm, wm), raw=raw1,
                          detail=L("PCIe link at full speed under load." if sev == "ok" else
                                   "The GPU link runs narrower or slower than it can under load.",
                                   "Link PCIe em velocidade total sob carga." if sev == "ok" else
                                   "O link da GPU roda mais estreito ou mais lento do que pode sob carga."),
                          fix=None if sev == "ok" else _h_fix("guide", "bios_update", L("Check BIOS and update it",
                                                                                         "Conferir e atualizar a BIOS"), effort=3)))
    # GPU-2 ReBAR
    bar1, vram = _h_num(g.get("bar1_mb")), _h_num(g.get("vram_mb"))
    if bar1 is None:
        out.append(_h_unknown("GPU-2", L("BAR1 size not reported by nvidia-smi", "tamanho do BAR1 não informado pelo "
                                         "nvidia-smi"), {"bar1_mb": bar1, "vram_mb": vram}))
    else:
        on = bool(vram) and bar1 >= vram * 0.95
        out.append(_h_res("GPU-2", "ok" if on else "info", value="%d MiB" % bar1, expected=">= %s MiB" % vram,
                          raw={"bar1_mb": bar1, "vram_mb": vram}, detail=L(
                              "Resizable BAR is on." if on else "Resizable BAR looks off (BAR1 %d MiB). Many HP BIOS versions "
                              "do not expose it; the driver only uses it in some games anyway." % bar1,
                              "Resizable BAR está ligado." if on else "Resizable BAR parece desligado (BAR1 %d MiB). Muitas "
                              "BIOS da HP não mostram a opção; o driver só usa em alguns jogos." % bar1)))
    # GPU-3 clock event reasons under load
    reasons = load.get("reasons_pct") or {}
    temp = _h_num(load.get("temp_max"))
    raw3 = {"reasons_pct": reasons, "temp_max": temp, "util_avg": util, "source": load.get("source"),
            "when": load.get("when")}
    if not reasons and temp is None:
        out.append(_h_unknown("GPU-3", L("needs a GPU load with telemetry", "precisa de uma carga na GPU com telemetria"),
                              raw3, fix=test_fix))
    else:
        hard = max(_h_num(reasons.get(k)) or 0 for k in ("hw_slowdown", "hw_thermal", "hw_power_brake"))
        swt = _h_num(reasons.get("sw_thermal")) or 0
        sev = "ok"
        if hard > 5:
            sev = "critical"
        elif hard > 0 or swt > 10 or (temp or 0) >= 87:
            sev = "major"
        elif swt >= 1 or (temp or 0) >= 83:
            sev = "minor"
        light = (_h_num(load.get("power_avg")) or 0) < 0.7 * (_h_num(g.get("power_default_w")) or 80)
        out.append(_h_res("GPU-3", sev, value=reasons, expected=L("no hardware or thermal slowdown",
                                                                  "sem redução por hardware ou temperatura"), raw=raw3,
                          conf="inferred" if light else "measured", evidence=L(
                              "Share of load samples with each reason: %s; max GPU temperature %s C (%s)." % (
                                  _h_compact(reasons), temp, load.get("source")),
                              "Porcentagem das amostras com cada motivo: %s; temperatura máxima da GPU %s C (%s)." % (
                                  _h_compact(reasons), temp, load.get("source"))),
                          detail=L("No thermal or hardware slowdown seen%s." % (" (but that load was light)" if light else ""),
                                   "Nenhuma redução por temperatura ou hardware%s." % (" (mas aquela carga foi leve)" if light else ""))
                          if sev == "ok" else L("The GPU slowed itself down under load (heat or power brake). Clean the "
                                                "vents, raise the back of the laptop, use the original charger.",
                                                "A GPU reduziu o próprio clock sob carga (calor ou freio de energia). Limpe "
                                                "as saídas de ar, levante a traseira do notebook, use o carregador original.")))
    # GPU-4 power limit under real load
    dflt, mx = _h_num(g.get("power_default_w") or load.get("default_w")), _h_num(g.get("power_max_w"))
    enf = _h_num(load.get("enforced_w")) if load.get("power_avg") is not None else None
    pavg, pmax = _h_num(load.get("power_avg")), _h_num(load.get("power_max"))
    cap_pct = _h_num(reasons.get("sw_power_cap")) or 0
    nvpcf = g.get("nvpcf")
    raw4 = {"default_w": dflt, "max_w": mx, "enforced_w": enf, "draw_avg_w": pavg, "draw_max_w": pmax,
            "sw_power_cap_pct": cap_pct, "nvpcf": nvpcf, "source": load.get("source"), "when": load.get("when")}
    hp_fix = _h_fix("tweak", c["hp_ref"], L("HP Performance mode (experimental): custom TGP + Dynamic Boost",
                                             "Modo Desempenho da HP (experimental): TGP customizado + Dynamic Boost"), effort=1)
    if isinstance(nvpcf, list) and not [x for x in nvpcf if str(x.get("status", "")).upper() == "OK"]:
        out.append(_h_res("GPU-4", "major", value=L("Platform Controllers device missing", "dispositivo Platform "
                                                    "Controllers ausente"), raw=raw4, fix=_h_fix(
            "guide", "nvidia_driver", L("Reinstall the NVIDIA driver", "Reinstalar o driver NVIDIA"), effort=2),
            detail=L("The 'NVIDIA Platform Controllers and Framework' device is missing or not working, so Dynamic Boost "
                     "cannot raise the GPU above its base power.", "O dispositivo 'NVIDIA Platform Controllers and "
                     "Framework' está ausente ou com problema, então o Dynamic Boost não consegue subir a potência da GPU.")))
    elif pavg is None or dflt is None:
        out.append(_h_unknown("GPU-4", L("judged only under a real GPU load (a game capture or VOLT's GPU stress)",
                                         "só é julgado com carga real na GPU (captura de jogo ou estresse de GPU do VOLT)"),
                              raw4, fix=test_fix))
    elif pavg < 0.7 * dflt and cap_pct <= 0 and (pmax or 0) <= dflt:
        out.append(_h_unknown("GPU-4", Lf(L("load too light: the GPU drew %.0f W of its %.0f W base with no limit active, "
                                            "so this says nothing about its power limit",
                                            "carga leve demais: a GPU puxou %.0f W dos %.0f W de base sem nenhum limite "
                                            "ativo, então isso não diz nada sobre o limite de potência"), pavg, dflt),
                              raw4, fix=test_fix))
    elif enf and enf < dflt * 0.97:
        out.append(_h_res("GPU-4", "critical", value="%.0f W" % enf, expected=">= %.0f W" % dflt, raw=raw4, fix=hp_fix,
                          detail=L("The GPU is held below its own base power (%.0f W of %.0f W): battery saver, a weak "
                                   "charger or the HP profile." % (enf, dflt), "A GPU está presa abaixo da própria potência "
                                   "base (%.0f W de %.0f W): economia de bateria, carregador fraco ou perfil da HP." % (enf, dflt))))
    elif (pmax or 0) > dflt * 1.02:
        out.append(_h_res("GPU-4", "ok", value="%.0f W peak" % pmax, expected="> %.0f W" % dflt, raw=raw4, detail=L(
            "The GPU goes above its %.0f W base under load: Dynamic Boost works." % dflt,
            "A GPU passa dos %.0f W de base sob carga: o Dynamic Boost funciona." % dflt)))
    elif mx and mx > dflt and cap_pct > 20:
        out.append(_h_res("GPU-4", "minor", value="%.0f W" % (pmax or pavg), expected="up to %.0f W" % mx, raw=raw4,
                          fix=hp_fix, gain=_h_gain(L("avg FPS in GPU-bound games", "FPS médio em jogos limitados pela GPU"),
                                                   3, 10, "avg_fps", p=0.5, source="R5 3.2, S2 2.2"),
                          detail=L("The GPU stays at its %.0f W base even when it hits the power limit; up to %.0f W is "
                                   "possible with HP's Performance profile (custom TGP + Dynamic Boost)." % (dflt, mx),
                                   "A GPU fica nos %.0f W de base mesmo batendo no limite de potência; até %.0f W é possível "
                                   "com o perfil Desempenho da HP (TGP customizado + Dynamic Boost)." % (dflt, mx))))
    else:
        out.append(_h_res("GPU-4", "ok", value="%.0f W" % pavg, raw=raw4, conf="inferred", detail=L(
            "No power limit seen under this load.", "Nenhum limite de potência visto nesta carga.")))
    # GPU-5 driver (version + branch + security floor)
    ver = g.get("driver") or health_nv_from_winver(g.get("win_driver_version"))
    de = health_nv_driver_eval(ver, inf_date=g.get("driver_date"))
    raw5 = {"version": ver, "inf_date": g.get("driver_date"), "eval": de, "intel_driver": g.get("intel_driver"),
            "intel_driver_date": g.get("intel_driver_date"), "ref_date": HEALTH_REF["date"]}
    nref = HEALTH_REF["nvidia"]
    drv_fix = _h_fix("guide", "nvidia_driver", L("Update the NVIDIA driver to %s" % nref["latest"],
                                                  "Atualizar o driver NVIDIA para %s" % nref["latest"]),
                     url=nref["url"], effort=2)
    if de["sev"] == "unknown":
        out.append(_h_unknown("GPU-5", L("driver version not readable", "versão do driver não foi lida"), raw5))
    else:
        evid5 = L("Driver %s (branch %s), INF date %s. Security floor %s; latest WHQL %s (%s). Reference table dated %s." % (
            de["version"], de["branch"], g.get("driver_date"), de["floor"], de["latest"], de["latest_date"],
            HEALTH_REF["date"]), "Driver %s (branch %s), data do INF %s. Mínimo de segurança %s; último WHQL %s (%s). "
            "Tabela de referência de %s." % (de["version"], de["branch"], g.get("driver_date"), de["floor"], de["latest"],
                                              de["latest_date"], HEALTH_REF["date"]))
        if de["patched"] == "no":
            det = L("Driver %s is missing the fixes for %d security holes NVIDIA disclosed in September 2026 (%d rated high). "
                    "Update to %s with a clean install. FPS does not change much; this is about security."
                    % (de["version"], nref["cves_geforce_windows"], nref["cves_high"], nref["latest"]),
                    "O driver %s está sem as correções de %d falhas de segurança que a NVIDIA divulgou em setembro de 2026 "
                    "(%d graves). Atualize para %s com instalação limpa. O FPS quase não muda; é questão de segurança."
                    % (de["version"], nref["cves_geforce_windows"], nref["cves_high"], nref["latest"]))
            gain = _h_gain(L("security (no FPS change expected)", "segurança (sem mudança de FPS esperada)"), 0, 0,
                           "security", p=1.0, source="S3 4.2", note=L("closes %d known security holes" % nref[
                               "cves_geforce_windows"], "fecha %d falhas de segurança conhecidas" % nref["cves_geforce_windows"]))
            out.append(_h_res("GPU-5", "major", value=de["version"], expected=de["floor"], raw=raw5, evidence=evid5,
                              detail=det, fix=drv_fix, gain=gain, urgency=5.0))
        elif de["sev"] in ("minor",):
            out.append(_h_res("GPU-5", "minor", value=de["version"], expected=de["latest"], raw=raw5, evidence=evid5,
                              fix=drv_fix, urgency=1.5, detail=L(
                                  "Driver %s is patched but getting old (%s days). %s is available." % (
                                      de["version"], de["age_days"], de["latest"]),
                                  "O driver %s tem as correções, mas está ficando velho (%s dias). Já existe o %s." % (
                                      de["version"], de["age_days"], de["latest"]))
                              if de["patched"] == "yes" else L("Driver %s has only part of the September 2026 security "
                                                                "fixes; %s has all of them." % (de["version"], de["latest"]),
                                                                "O driver %s tem só parte das correções de segurança de "
                                                                "setembro de 2026; o %s tem todas." % (de["version"], de["latest"]))))
        else:
            out.append(_h_res("GPU-5", "ok" if de["sev"] == "ok" else "info", value=de["version"], expected=de["floor"],
                              raw=raw5, evidence=evid5, detail=L(
                                  "Driver is patched%s. No need to chase every new release." % (
                                      "" if de["behind"] == 0 else " (%d newer release out)" % de["behind"]),
                                  "Driver com as correções%s. Não precisa correr atrás de toda versão nova." % (
                                      "" if de["behind"] == 0 else " (saiu %d versão mais nova)" % de["behind"]))))
    # GPU-6 games pinned to the RTX
    games = f.get("games")
    if games is None:
        out.append(_h_unknown("GPU-6", L("game list not readable", "lista de jogos não foi lida"), {}))
    elif not f.get("hw", {}).get("hybrid", True) and len([x for x in f.get("displays") or [] if "intel" in str(
            x.get("adapter", "")).lower()]) == 0:
        out.append(_h_res("GPU-6", "na", raw={"games": len(games)}, detail=L("Not a hybrid laptop.", "Não é híbrido.")))
    else:
        missing = [x.get("name") for x in games if str(x.get("gpu_pref") or "").strip() not in ("2",)]
        rawg = {"games": len(games), "without_pref": missing}
        if not missing:
            out.append(_h_res("GPU-6", "ok", value="%d/%d" % (len(games), len(games)), raw=rawg, detail=L(
                "Every detected game is set to the RTX in Windows.", "Todos os jogos detectados estão na RTX no Windows.")))
        else:
            out.append(_h_res("GPU-6", "major", value="%d of %d without preference" % (len(missing), len(games)),
                              expected="GpuPreference=2", raw=rawg, conf="inferred",
                              evidence=L("Without GpuPreference=2: %s." % ", ".join(missing[:8]) + (
                                  " +%d" % (len(missing) - 8) if len(missing) > 8 else ""),
                                  "Sem GpuPreference=2: %s." % ", ".join(missing[:8]) + (
                                      " +%d" % (len(missing) - 8) if len(missing) > 8 else "")),
                              fix=_h_fix("tweak", "game_gpu_pref", L("Pin detected games to the RTX",
                                                                     "Fixar os jogos detectados na RTX"), effort=1),
                              gain=_h_gain(L("avg FPS, only for a game that was running on the Intel chip",
                                             "FPS médio, só para um jogo que estava rodando no chip da Intel"), 0, 20,
                                           "avg_fps", p=0.3, source="S11 GPU-6"),
                              detail=L("%d games have no Windows GPU preference. The NVIDIA driver usually picks the RTX "
                                       "for known games anyway, so the real gain is uncertain, but pinning them removes the "
                                       "risk and is fully reversible." % len(missing),
                                       "%d jogos não têm preferência de GPU no Windows. O driver NVIDIA normalmente já "
                                       "escolhe a RTX para jogos conhecidos, então o ganho real é incerto, mas fixar tira o "
                                       "risco e dá para desfazer." % len(missing))))
    return out


def _h_join_conn(rows, conn):
    """Fill output_tech from WmiMonitorConnectionParams when display_paths did not provide it (PnP id join)."""
    if not conn or any(_h_tech(r) is not None for r in rows):
        return rows
    for cn in conn:
        m = re.match(r"(?i)DISPLAY\\([A-Z0-9]+)\\", str(cn.get("inst") or ""))
        if not m:
            continue
        pnp = m.group(1).upper()
        hits = [r for r in rows if any(pnp in str(v).upper() for v in r.values() if isinstance(v, str))]
        if len(hits) == 1:
            hits[0]["output_tech_code"] = safe_int(cn.get("tech"))
    return rows


def _hc_display(f, c):
    rows = _h_join_conn([dict(r) for r in (f.get("displays") or [])], f.get("conn"))
    hw = f.get("hw") or {}
    out = []
    if not rows:
        for cid in ("DSP-1", "DSP-2", "DSP-3", "DSP-4"):
            out.append(_h_unknown(cid, L("no screen information", "sem informação das telas"), {}))
        return out
    rt = health_routing(rows, hw)
    view = [{"device": r.get("device"), "adapter": r.get("adapter"), "hz": r.get("hz"), "max_hz": r.get("max_hz"),
             "output_tech": _h_tech(r), "internal": r.get("internal"), "primary": r.get("primary"),
             "edid_name": r.get("edid_name")} for r in rows]
    raw = {"screens": view, "routing": {k: v for k, v in rt.items() if k not in ("advice", "steps", "internal_note")},
           "wmi_connections": f.get("conn"), "b1_routing_advice": f.get("b1_routing_advice")}
    lines_en, lines_pt = [], []
    for r in rows:
        tech = _h_tech(r)
        tname = {5: "HDMI", 10: "DisplayPort/USB-C", 11: "internal (eDP)", 0x80000000: "internal",
                 -2147483648: "internal", 18: "DisplayPort (USB tunnel)"}.get(tech, "?")
        lines_en.append("%s %sx%s %s Hz on %s, connector %s%s" % (str(r.get("device", "")).replace("\\\\.\\", ""),
                        r.get("width"), r.get("height"), r.get("hz"), r.get("adapter"), tname,
                        ", primary" if r.get("primary") else ""))
        lines_pt.append("%s %sx%s %s Hz em %s, conector %s%s" % (str(r.get("device", "")).replace("\\\\.\\", ""),
                        r.get("width"), r.get("height"), r.get("hz"), r.get("adapter"),
                        tname.replace("internal", "interno"), ", principal" if r.get("primary") else ""))
    evid = L("; ".join(lines_en) + ("." if rt.get("connector_known") else ". Connector types not read: port inferred from "
                                    "the screens' adapters and mode lists."),
             "; ".join(lines_pt) + ("." if rt.get("connector_known") else ". Tipos de conector não lidos: porta deduzida "
                                    "pelos adaptadores e listas de modos das telas."))
    case = rt.get("case")
    hz = rt.get("gaming_hz") or 0
    if case == "no_dgpu":
        out.append(_h_res("DSP-1", "na", raw=raw, evidence=evid, detail=L("No dedicated GPU.", "Sem GPU dedicada.")))
    elif case == "ok":
        det = rt["advice"]
        if rt.get("internal_note"):
            det = L(det["en"] + " " + rt["internal_note"]["en"], det["pt"] + " " + rt["internal_note"]["pt"])
        out.append(_h_res("DSP-1", "ok", value=rt.get("gaming_vendor"), raw=raw, evidence=evid, detail=det))
    else:
        rendered_igpu = "intel" in str(((f.get("load") or {}).get("gpu") or {}).get("renderer", "")).lower()
        sev = "critical" if rendered_igpu else ("major" if hz > 75 else "minor")
        ref = "mux_discrete" if case in ("internal_on_igpu", "hdmi_on_igpu") else "display_cable"
        fix = _h_fix("guide", ref, L("Plug the %d Hz monitor into HDMI (wired to the RTX)" % hz,
                                     "Ligar o monitor de %d Hz no HDMI (ligado à RTX)" % hz) if ref == "display_cable" else
                     L("Discrete mode (MUX) in the BIOS", "Modo Discreto (MUX) na BIOS"), effort=3)
        det = rt["advice"]
        if rt.get("internal_note"):
            det = L(det["en"] + " " + rt["internal_note"]["en"], det["pt"] + " " + rt["internal_note"]["pt"])
        p = 1.0 if rt.get("connector_known") else 0.9
        out.append(_h_res("DSP-1", sev, value=L("%d Hz screen on the Intel chip" % hz, "Tela de %d Hz no chip da Intel" % hz),
                          expected=L("gaming screen on the RTX", "tela de jogo na RTX"), raw=raw, evidence=evid, detail=det,
                          conf="measured" if rt.get("connector_known") else "inferred", fix=fix,
                          gain=_h_gain(L("avg FPS and input latency on the gaming screen (G-SYNC becomes possible)",
                                         "FPS médio e latência na tela de jogo (G-SYNC passa a ser possível)"), 5, 15,
                                       "avg_fps", p=p, source="S2 1.5, R5 3.2", note=L(
                                           "Estimate from MUX tests in reviews; VOLT measures it A/B with PresentMon after the swap.",
                                           "Estimativa de testes de MUX em reviews; o VOLT mede A/B com PresentMon depois da troca."))))
        out[-1]["steps"] = rt.get("steps") or []
    # DSP-2 refresh in use vs max
    gaps = []
    for r in rows:
        cur, mx = _h_num(r.get("hz")), _h_num(r.get("max_hz"))
        if cur is not None and mx is not None and cur < mx - 1:
            gaps.append((r.get("device"), cur, mx))
    if any(_h_num(r.get("hz")) is None for r in rows):
        out.append(_h_unknown("DSP-2", L("refresh rates not readable", "taxas de atualização não foram lidas"), {"screens": view}))
    elif not gaps:
        out.append(_h_res("DSP-2", "ok", value=[r.get("hz") for r in rows], raw={"screens": view}, evidence=L(
            "In use / max: %s." % ", ".join("%s/%s Hz" % (r.get("hz"), r.get("max_hz")) for r in rows),
            "Em uso / máximo: %s." % ", ".join("%s/%s Hz" % (r.get("hz"), r.get("max_hz")) for r in rows)),
            detail=L("Every screen runs at its maximum refresh rate.", "Todas as telas rodam na taxa máxima.")))
    else:
        big = any(mx >= 100 for _d, _c, mx in gaps)
        out.append(_h_res("DSP-2", "major" if big else "minor", value=gaps, raw={"screens": view, "gaps": gaps},
                          fix=_h_fix("fix", "refresh_rate", L("Set every screen to its max refresh", "Colocar cada tela "
                                                              "na taxa máxima"), effort=1),
                          gain=_h_gain(L("motion clarity and input latency", "nitidez de movimento e latência"), 5, 20,
                                       "latency", p=0.9, source="S11 DSP-2"),
                          detail=L("A screen runs below its max refresh: %s." % ", ".join(
                              "%s %s of %s Hz" % (d, c_, m) for d, c_, m in gaps), "Uma tela roda abaixo da taxa máxima: %s."
                              % ", ".join("%s %s de %s Hz" % (d, c_, m) for d, c_, m in gaps))))
    # DSP-3 HDR (info only)
    hdr = [(r.get("device"), r.get("hdr_supported"), r.get("hdr_on")) for r in rows]
    if all(h[1] is None for h in hdr):
        out.append(_h_unknown("DSP-3", L("HDR state not read", "estado do HDR não foi lido"), {"hdr": hdr}))
    else:
        out.append(_h_res("DSP-3", "info", value=hdr, raw={"hdr": hdr}, detail=L(
            "HDR does not change FPS. If HDR is on, keep Auto HDR on or SDR games can look washed out.",
            "HDR não muda FPS. Se o HDR estiver ligado, deixe o HDR Automático ligado ou jogos SDR podem ficar lavados.")))
    # DSP-4 VRR
    dx = (f.get("reg") or {}).get("dx_global") or [None, None]
    dxs = str(dx[1] or "") if dx[0] else ""
    m = re.search(r"VRROptimizeEnable=(\d)", dxs)
    vrr_cap = [r.get("device") for r in rows if len(r.get("rates") or []) >= 3 and min(r["rates"]) < 59
               and max(r["rates"]) >= 100]
    raw4 = {"vrr_capable_hint": vrr_cap, "DirectXUserGlobalSettings": dxs or None, "read": dx[0]}
    if m and m.group(1) == "0" and vrr_cap:
        out.append(_h_res("DSP-4", "minor", value="VRROptimizeEnable=0", raw=raw4, fix=_h_fix(
            "tweak", "vrr_optimize", L("Turn on Windows variable refresh", "Ligar a taxa variável do Windows"), effort=1),
            detail=L("A screen looks VRR capable but Windows variable refresh is off.",
                     "Uma tela parece suportar VRR, mas a taxa variável do Windows está desligada.")))
    else:
        out.append(_h_res("DSP-4", "info", value=vrr_cap, raw=raw4, conf="inferred", detail=L(
            "VRR hint on: %s. G-SYNC state lives in the NVIDIA driver and only works on a screen wired to the RTX."
            % (", ".join(str(x).replace("\\\\.\\", "") for x in vrr_cap) or "none"),
            "Indício de VRR em: %s. O estado do G-SYNC fica no driver NVIDIA e só funciona numa tela ligada à RTX."
            % (", ".join(str(x).replace("\\\\.\\", "") for x in vrr_cap) or "nenhuma"))))
    return out


def _h_reg_state(pair):
    """[exists, value] -> "on"/"off"/"default"/None (unreadable)."""
    if not pair or pair[0] is None:
        return None
    if pair[0] is False:
        return "default"
    return pair[1]


def _hc_windows(f, c):
    out = []
    osi = f.get("os") or {}
    build, ubr = str(osi.get("build") or ""), safe_int(osi.get("ubr"))
    ref = HEALTH_REF["windows"].get(build)
    raw1 = {"build": build, "ubr": ubr, "display_version": osi.get("display_version"), "edition": osi.get("edition"),
            "reference": ref, "ref_date": HEALTH_REF["date"]}
    upd = _h_fix("guide", "windows_update", L("Settings > Windows Update", "Configurações > Windows Update"),
                 url="https://learn.microsoft.com/en-us/windows/release-health/windows11-release-information", effort=2)
    home_pro = str(osi.get("edition") or "").lower() in ("core", "coresinglelanguage", "corecountryspecific", "professional",
                                                          "home", "pro", "")
    stale = (_h_days_since(HEALTH_REF["date"]) or 0) > 45
    if build == "26100" and home_pro:
        out.append(_h_res("WIN-1", "major", value="%s.%s (24H2)" % (build, ubr), expected="26200 (25H2) or newer",
                          raw=raw1, fix=upd, detail=L("Windows 11 24H2 Home/Pro no longer gets updates. Move to 25H2 in "
                                                      "Windows Update.", "O Windows 11 24H2 Home/Pro não recebe mais "
                                                      "atualizações. Atualize para o 25H2 no Windows Update.")))
    elif ref is None or not ref.get("latest_b"):
        out.append(_h_unknown("WIN-1", L("build %s is not in VOLT's reference table (dated %s)" % (build, HEALTH_REF["date"]),
                                         "build %s não está na tabela de referência do VOLT (de %s)" % (build, HEALTH_REF["date"])),
                              raw1, fix=upd))
    elif ubr is None:
        out.append(_h_unknown("WIN-1", L("patch number (UBR) not read; compare with %s.%d" % (build, ref["latest_b"]),
                                         "número do patch (UBR) não foi lido; compare com %s.%d" % (build, ref["latest_b"])),
                              raw1, fix=upd))
    else:
        exp = "%s.%d (%s)" % (build, ref["latest_b"], ref["latest_b_date"])
        if ubr >= ref["latest_b"]:
            out.append(_h_res("WIN-1", "ok", value="%s.%d" % (build, ubr), expected=exp, raw=raw1,
                              conf="inferred" if stale else "measured", detail=L(
                                  "Windows %s is up to date with the latest security update (as of %s)." % (
                                      ref["name"], HEALTH_REF["date"]), "Windows %s está com a última atualização de "
                                  "segurança (referência de %s)." % (ref["name"], HEALTH_REF["date"]))))
        else:
            out.append(_h_res("WIN-1", "minor", value="%s.%d" % (build, ubr), expected=exp, raw=raw1, fix=upd,
                              conf="inferred" if stale else "measured", urgency=1.0, detail=L(
                                  "Windows is behind the latest security update %s.%d (%s). Install it in Windows Update."
                                  % (build, ref["latest_b"], ref.get("latest_b_kb", "")),
                                  "O Windows está atrás da última atualização de segurança %s.%d (%s). Instale pelo "
                                  "Windows Update." % (build, ref["latest_b"], ref.get("latest_b_kb", "")))))
    # WIN-2
    reasons, up = f.get("reboot"), _h_num(f.get("uptime_days"))
    raw2 = {"reboot_pending": reasons, "uptime_days": up}
    if reasons is None:
        out.append(_h_unknown("WIN-2", L("pending restart not readable", "reinício pendente não foi lido"), raw2))
    else:
        txt = " ".join(str(x) for x in reasons).lower()
        real = any(k in txt for k in ("cbs", "component", "windowsupdate", "wu", "updateexe", "rebootrequired"))
        sev = "minor" if real else ("info" if reasons or (up or 0) >= 7 else "ok")
        out.append(_h_res("WIN-2", sev, value=reasons or (L("up %.1f days" % up, "ligado há %.1f dias" % up) if up is not None else None),
                          raw=raw2, fix=_h_fix("guide", "restart", L("Restart Windows", "Reiniciar o Windows"), effort=2)
                          if sev == "minor" else None,
                          detail=L("Restart to finish installing updates." if real else "No restart pending." if sev == "ok"
                                   else "Long uptime or a minor pending rename; a restart now and then helps.",
                                   "Reinicie para terminar de instalar atualizações." if real else "Nenhum reinício "
                                   "pendente." if sev == "ok" else "Muito tempo ligado ou renomeação pendente; reiniciar "
                                   "de vez em quando ajuda.")))
    reg = f.get("reg") or {}
    # WIN-4 Game Mode (absent = on)
    st = _h_reg_state(reg.get("game_mode"))
    raw4 = {"AutoGameModeEnabled": reg.get("game_mode")}
    if st is None:
        out.append(_h_unknown("WIN-4", L("registry not readable", "registro não foi lido"), raw4))
    elif st == 0:
        out.append(_h_res("WIN-4", "minor", value=0, expected=1, raw=raw4, fix=_h_fix(
            "tweak", "game_mode_on", L("Turn Game Mode on", "Ligar o Modo de Jogo"), effort=1),
            detail=L("Game Mode is turned off.", "O Modo de Jogo está desligado.")))
    else:
        out.append(_h_res("WIN-4", "ok", value=st, raw=raw4, conf="inferred" if st == "default" else "measured",
                          detail=L("Game Mode is on%s." % (" (Windows default: value not set)" if st == "default" else ""),
                                   "Modo de Jogo ligado%s." % (" (padrão do Windows: valor não definido)" if st == "default" else ""))))
    # WIN-5 HAGS
    st = _h_reg_state(reg.get("hags"))
    raw5 = {"HwSchMode": reg.get("hags")}
    hfix = _h_fix("tweak", "hags_on", L("Turn on hardware-accelerated GPU scheduling (restart)",
                                        "Ligar o agendamento de GPU acelerado por hardware (reiniciar)"), effort=1)
    hgain = _h_gain(L("avg FPS (needed for DLSS Frame Generation)", "FPS médio (exigido pelo DLSS Frame Generation)"), 0, 2,
                    "avg_fps", p=0.5, source="S11 WIN-5")
    if st is None:
        out.append(_h_unknown("WIN-5", L("registry not readable", "registro não foi lido"), raw5))
    elif st == 2:
        out.append(_h_res("WIN-5", "ok", value=2, raw=raw5, detail=L("HAGS is on.", "HAGS ligado.")))
    elif st == "default":
        out.append(_h_res("WIN-5", "minor", value=L("not set", "não definido"), expected=2, raw=raw5, conf="inferred",
                          fix=hfix, gain=hgain, detail=L("HAGS is not set, so the driver decides and VOLT cannot confirm it "
                                                         "is on. Effect is small (about 2%) but DLSS Frame Generation needs it.",
                                                         "O HAGS não está definido, então o driver decide e o VOLT não "
                                                         "consegue confirmar que está ligado. O efeito é pequeno (cerca de "
                                                         "2%), mas o DLSS Frame Generation precisa dele.")))
    else:
        out.append(_h_res("WIN-5", "minor", value=st, expected=2, raw=raw5, fix=hfix, gain=hgain, detail=L(
            "HAGS is off.", "HAGS desligado.")))
    # WIN-6 windowed optimizations
    dx = reg.get("dx_global")
    st = _h_reg_state(dx)
    raw6 = {"DirectXUserGlobalSettings": dx}
    if st is None:
        out.append(_h_unknown("WIN-6", L("registry not readable", "registro não foi lido"), raw6))
    else:
        m = re.search(r"SwapEffectUpgradeEnable=(\d)", str(st)) if st != "default" else None
        if m and m.group(1) == "0":
            out.append(_h_res("WIN-6", "minor", value=0, expected=1, raw=raw6, fix=_h_fix(
                "tweak", "windowed_opt", L("Turn on optimizations for windowed games", "Ligar otimizações para jogos em "
                                           "janela"), effort=1), detail=L(
                "Optimizations for windowed games are off (older DX10/11 games keep the slower presentation path).",
                "Otimizações para jogos em janela desligadas (jogos DX10/11 antigos ficam no caminho de apresentação mais lento).")))
        else:
            out.append(_h_res("WIN-6", "ok", value=1 if m else L("default", "padrão"), raw=raw6,
                              conf="measured" if m else "inferred", detail=L(
                                  "Optimizations for windowed games: on or Windows default.",
                                  "Otimizações para jogos em janela: ligadas ou no padrão do Windows.")))
    # WIN-7 background recording
    st = _h_reg_state(reg.get("hist_capture"))
    raw7 = {"HistoricalCaptureEnabled": reg.get("hist_capture")}
    if st is None:
        out.append(_h_unknown("WIN-7", L("registry not readable", "registro não foi lido"), raw7))
    elif st == 1:
        out.append(_h_res("WIN-7", "minor", value=1, expected=0, raw=raw7, fix=_h_fix(
            "tweak", "gamebar_bg_recording_off", L("Turn off background recording", "Desligar a gravação em segundo plano"),
            effort=1), gain=_h_gain(L("avg FPS", "FPS médio"), 1, 3, "avg_fps", p=0.8, source="S11 WIN-7"),
            detail=L("Game Bar keeps recording the last minutes in the background (continuous video encoding).",
                     "A Game Bar fica gravando os últimos minutos em segundo plano (codificação de vídeo contínua).")))
    else:
        out.append(_h_res("WIN-7", "ok", value=st, raw=raw7, conf="inferred" if st == "default" else "measured",
                          detail=L("Background recording is off.", "Gravação em segundo plano desligada.")))
    # WIN-8 VBS / Memory Integrity, anti-cheat aware
    vbs = f.get("vbs") or {}
    ac_known = f.get("anticheats") is not None
    acs = [a for a in (f.get("anticheats") or []) if a.get("present", True) or a.get("declared")]
    needs = [a.get("name") for a in acs if a.get("needs_vbs") or str(a.get("id", "")).lower() in ("faceit", "vanguard")
             or str(a.get("name", "")).lower() in ("faceit", "vanguard")]
    raw8 = {"vbs_running": vbs.get("vbs_running"), "vbs_status": vbs.get("vbs_status"), "hvci": vbs.get("hvci"),
            "anticheats": [a.get("name") for a in acs] if ac_known else None, "requires_vbs": needs}
    if vbs.get("vbs_running") is None and vbs.get("hvci") is None:
        out.append(_h_unknown("WIN-8", L("VBS state not readable", "estado do VBS não foi lido"), raw8,
                              weight=6 if needs else 2, pillar="cmp" if needs else "fps"))
    elif needs:
        who = ", ".join(needs)
        if not vbs.get("vbs_running"):
            out.append(_h_res("WIN-8", "critical", value=L("VBS off", "VBS desligado"), raw=raw8, weight=6, pillar="cmp",
                              fix=_h_fix("guide", "faceit_requirements", L("Turn VBS back on (Core isolation)",
                                                                           "Religar o VBS (Isolamento de núcleo)"),
                                         url="https://support.faceit.com/hc/en-us/articles/23117181142556", effort=2),
                              detail=L("%s requires VBS and IOMMU; without them it will not let you play." % who,
                                       "%s exige VBS e IOMMU; sem eles não deixa jogar." % who)))
        elif not vbs.get("hvci"):
            out.append(_h_res("WIN-8", "minor", value=L("Memory Integrity off", "Integridade de Memória desligada"),
                              raw=raw8, weight=6, pillar="cmp", detail=L(
                                  "%s may require Memory Integrity; turn it on if the anti-cheat asks." % who,
                                  "%s pode exigir a Integridade de Memória; ligue se o anti-cheat pedir." % who)))
        else:
            out.append(_h_res("WIN-8", "ok", value=L("kept ON", "mantido LIGADO"), raw=raw8, weight=6, pillar="cmp",
                              detail=L("VBS and Memory Integrity stay ON because %s requires them. VOLT never offers turning "
                                       "them off on this PC." % who,
                                       "VBS e Integridade de Memória ficam LIGADOS porque o %s exige. O VOLT nunca oferece "
                                       "desligar neste PC." % who)))
    elif not ac_known or _h_games_need_vbs(f):
        out.append(_h_res("WIN-8", "info", value=L("kept ON", "mantido LIGADO"), raw=raw8, weight=6, pillar="cmp",
                          conf="inferred", detail=L("VBS/Memory Integrity: %s. %s, so VOLT keeps them ON and does not "
                                                    "suggest any change (FACEIT and Vanguard require them)." % (
                                                        "on" if vbs.get("hvci") else "off",
                                                        "The anti-cheat list could not be read" if not ac_known else
                                                        "You have %s installed" % _h_games_need_vbs(f)),
                                                    "VBS/Integridade de Memória: %s. %s, então o VOLT mantém LIGADO e não "
                                                    "sugere mudança (FACEIT e Vanguard exigem)." % (
                                                        "ligado" if vbs.get("hvci") else "desligado",
                                                        "A lista de anti-cheats não foi lida" if not ac_known else
                                                        "Você tem %s instalado" % _h_games_need_vbs(f)))))
    else:
        if vbs.get("hvci"):
            out.append(_h_res("WIN-8", "minor", value=L("Memory Integrity on", "Integridade de Memória ligada"), raw=raw8,
                              weight=2, pillar="fps", fix=_h_fix("guide", "hvci_tradeoff", L(
                                  "Memory Integrity: security vs FPS trade-off", "Integridade de Memória: segurança vs FPS"),
                                  effort=2), gain=_h_gain(L("avg FPS", "FPS médio"), 0, 5, "avg_fps", p=0.8, source="R5 3.2"),
                              no_top=True,
                              detail=L("Memory Integrity costs a little performance in some games. It is a security "
                                       "feature; only turn it off knowingly, and never if you start playing FACEIT or "
                                       "Valorant.", "A Integridade de Memória custa um pouco de desempenho em alguns jogos. "
                                       "É um recurso de segurança; só desligue sabendo disso, e nunca se for jogar FACEIT "
                                       "ou Valorant.")))
        else:
            out.append(_h_res("WIN-8", "ok" if not vbs.get("vbs_running") else "info", value=raw8["vbs_status"], raw=raw8,
                              weight=2, pillar="fps", detail=L("Memory Integrity is off.", "Integridade de Memória desligada.")))
    # WIN-9 background VMs
    bg = f.get("background") or {}
    procs = (bg.get("top_mem") or []) + (bg.get("top_cpu") or [])
    vms = {}
    for p in procs:
        nm = str(p.get("name") or "").lower()
        if nm in ("vmmem", "vmmemwsl", "vmwp.exe", "vmmem.exe", "vmmemwsl.exe"):
            vms[p.get("pid")] = p
    raw9 = {"vm_processes": list(vms.values())}
    if not bg:
        out.append(_h_unknown("WIN-9", L("process list not readable", "lista de processos não foi lida"), raw9))
    else:
        big = [p for p in vms.values() if (_h_num(p.get("mem_mb")) or 0) > 500]
        if big:
            mb = sum(_h_num(p.get("mem_mb")) or 0 for p in big)
            out.append(_h_res("WIN-9", "minor", value="%d MB" % mb, expected=L("no VM while gaming", "nenhuma VM durante o jogo"),
                              raw=raw9, fix=_h_fix("guide", "wsl_shutdown", L("Run 'wsl --shutdown' before gaming",
                                                                                "Rodar 'wsl --shutdown' antes de jogar"),
                                                   effort=2), gain=_h_gain(L("1% low FPS and free RAM", "FPS 1% low e RAM livre"),
                                                                           0, 3, "p1_low", p=0.6, source="S11 WIN-9"),
                              detail=L("A virtual machine (WSL2 or Docker) holds %d MB of RAM and can wake CPU cores while "
                                       "you play. 'wsl --shutdown' stops it; it starts again when you open WSL. This does "
                                       "not touch VBS, which FACEIT needs." % mb,
                                       "Uma máquina virtual (WSL2 ou Docker) segura %d MB de RAM e pode acordar núcleos da "
                                       "CPU enquanto você joga. 'wsl --shutdown' para ela; ela volta quando você abrir o "
                                       "WSL. Isso não mexe no VBS, que o FACEIT exige." % mb)))
        else:
            out.append(_h_res("WIN-9", "ok", raw=raw9, detail=L("No virtual machine running in the background.",
                                                                "Nenhuma máquina virtual rodando em segundo plano.")))
    return out


def _h_games_need_vbs(f):
    """Games whose competitive platform requires VBS (CS2 on FACEIT, Valorant on Vanguard): never offer HVCI off."""
    names = []
    for g in f.get("games") or []:
        nm, appid = str(g.get("name") or ""), str(g.get("appid") or "")
        if appid == "730" or re.search(r"(?i)counter-strike 2", nm):
            names.append("Counter-Strike 2 (FACEIT)")
        elif re.search(r"(?i)valorant", nm):
            names.append("Valorant (Vanguard)")
    return ", ".join(names)


def _hc_power(f, c):
    out = []
    pw = f.get("power") or {}
    hw = f.get("hw") or {}
    raw1 = dict(pw)
    ov = pw.get("overlay")
    name = str(pw.get("scheme_name") or "")
    saver = "a1841308-3541-4fab-bc81-f71556f20b4a" in str(pw.get("scheme_guid") or "").lower() or "saver" in name.lower() \
        or "economia" in name.lower()
    pfix = _h_fix("tweak", "power_mode_best", L("Power mode: Best performance (on AC)", "Modo de energia: Melhor "
                                                "desempenho (na tomada)"), effort=1)
    if ov is None and not pw.get("scheme_guid"):
        out.append(_h_unknown("PWR-1", L("power settings not readable", "configurações de energia não foram lidas"), raw1))
    else:
        problems = []
        if saver:
            problems.append(L("Power saver plan", "plano Economia de energia"))
        if ov in ("balanced", "better_performance", "best_efficiency"):
            problems.append(L("power mode %s" % ov, "modo de energia %s" % ov))
        if pw.get("proc_max_ac") is not None and safe_int(pw.get("proc_max_ac"), 100) < 100:
            problems.append(L("max processor state %s%% on AC" % pw.get("proc_max_ac"),
                              "estado máximo do processador %s%% na tomada" % pw.get("proc_max_ac")))
        if pw.get("boost_ac") is not None and safe_int(pw.get("boost_ac"), 1) == 0:
            problems.append(L("turbo boost disabled on AC", "turbo desligado na tomada"))
        evid = L("Plan %s (%s), power mode %s, on AC: %s, max processor state %s, boost mode %s." % (
            name, pw.get("scheme_guid"), ov, pw.get("on_ac"), pw.get("proc_max_ac"), pw.get("boost_ac")),
            "Plano %s (%s), modo de energia %s, na tomada: %s, estado máximo do processador %s, modo turbo %s." % (
                name, pw.get("scheme_guid"), ov, pw.get("on_ac"), pw.get("proc_max_ac"), pw.get("boost_ac")))
        if problems:
            out.append(_h_res("PWR-1", "major", value=", ".join(p["en"] for p in problems), expected="Best performance",
                              raw=raw1, evidence=evid, fix=pfix, gain=_h_gain(L("avg FPS (CPU-bound)", "FPS médio (CPU)"),
                                                                              3, 10, "avg_fps", p=0.8, source="S11 PWR-1"),
                              detail=L("Power settings limit the CPU: %s." % ", ".join(p["en"] for p in problems),
                                       "As configurações de energia limitam a CPU: %s." % ", ".join(p["pt"] for p in problems))))
        else:
            out.append(_h_res("PWR-1", "ok", value="%s + %s" % (name, ov), raw=raw1, evidence=evid,
                              conf="measured" if ov else "inferred",
                              detail=L("Balanced plan with the Best performance power mode: the right setup on a laptop "
                                       "(Ultimate/High performance plans add nothing here).",
                                       "Plano Equilibrado com modo de energia Melhor desempenho: o certo em notebook (os "
                                       "planos Desempenho máximo/Alto desempenho não acrescentam nada aqui).")))
    # PWR-2 on AC
    if pw.get("on_ac") is None:
        out.append(_h_unknown("PWR-2", L("power source not readable", "fonte de energia não foi lida"), raw1))
    elif pw.get("on_ac") or not pw.get("has_battery", True):
        out.append(_h_res("PWR-2", "ok", value=L("on AC", "na tomada"), raw=raw1, detail=L(
            "Plugged in. Use HP's original barrel charger while gaming (USB-C charging cannot feed CPU + GPU at full power).",
            "Na tomada. Use o carregador original da HP (plugue redondo) para jogar (carregar pela USB-C não alimenta CPU + "
            "GPU no máximo).")))
    else:
        out.append(_h_res("PWR-2", "major", value=L("on battery", "na bateria"), raw=raw1, fix=_h_fix(
            "guide", "charger", L("Plug in the original charger", "Ligar o carregador original"), effort=2), detail=L(
            "Running on battery: CPU and GPU are held back. Scores and tests are only meaningful on AC.",
            "Rodando na bateria: CPU e GPU ficam limitadas. Notas e testes só valem na tomada.")))
    # PWR-4 sustained CPU clock
    load = f.get("load") or {}
    cpu = load.get("cpu") or {}
    early, late = _h_num(cpu.get("early_mhz")), _h_num(cpu.get("late_mhz"))
    hp_ref = c["hp_ref"]
    hp_fix = _h_fix("tweak", hp_ref, L("HP Performance mode (experimental), then measure A/B in Tune Lab",
                                        "Modo Desempenho da HP (experimental), depois medir A/B no Tune Lab"), effort=1)
    raw4 = {"early_mhz": early, "late_mhz": late, "limit_pct_avg": cpu.get("limit_pct_avg"), "step_s": cpu.get("step_s"),
            "seconds": cpu.get("seconds"), "tz_static": load.get("tz_static"), "source": cpu.get("source"),
            "when": cpu.get("when"), "idle_perf_limit_pct": (f.get("perf") or {}).get("perf_limit_pct"),
            "firmware_limit_events_37": _h_evk(f.get("events") or {}, "cpu_limit", "kpp37")}
    if not early or not late:
        out.append(_h_unknown("PWR-4", L("needs a sustained all-core load: run the deep scan or the CPU stress test",
                                         "precisa de uma carga sustentada em todos os núcleos: rode a verificação completa "
                                         "ou o teste de estresse da CPU"), raw4,
                              fix=_h_fix("tool", "scan:deep", L("Run the deep scan", "Rodar a verificação completa"), effort=1)))
    else:
        ratio = late / early
        raw4["ratio"] = round(ratio, 3)
        sev = "ok" if ratio >= 0.85 else ("minor" if ratio >= 0.75 else "major")
        lim = _h_num(cpu.get("limit_pct_avg"))
        power_step = sev != "ok" and (lim is None or lim >= 99)
        step = cpu.get("step_s")
        when_en = (" after about %s s" % int(step)) if step else ""
        when_pt = (" depois de uns %s s" % int(step)) if step else ""
        evid = L("Effective P-core clock %.0f MHz in the first seconds, %.0f MHz at the end (%.0f%%)%s; %% Performance "
                 "Limit average %s; source: %s, %s." % (early, late, 100 * (ratio - 1), when_en, lim, cpu.get("source"),
                                                        cpu.get("when")),
                 "Clock efetivo dos núcleos P %.0f MHz nos primeiros segundos, %.0f MHz no fim (%.0f%%)%s; %% Performance "
                 "Limit médio %s; fonte: %s, %s." % (early, late, 100 * (ratio - 1), when_pt, lim, cpu.get("source"),
                                                     cpu.get("when")))
        if sev == "ok":
            out.append(_h_res("PWR-4", "ok", value="%.2f" % ratio, expected=">= 0.85", raw=raw4, evidence=evid, detail=L(
                "The CPU keeps its clock under a long load.", "A CPU mantém o clock numa carga longa.")))
        else:
            if power_step:
                det = L("Under a long all-core load the CPU holds %.0f MHz, then steps down to %.0f MHz%s. That is the "
                        "designed step from the short-term power limit (PL2) to the long-term one (PL1), not overheating "
                        "(Windows' limit counter stayed at %s). The long-term limit comes from HP's thermal profile, and "
                        "without OMEN Gaming Hub the laptop stays on Default. Lever: VOLT's HP Performance mode "
                        "(experimental), measured A/B in Tune Lab before you keep it."
                        % (early, late, when_en, lim if lim is not None else "100"),
                        "Numa carga longa em todos os núcleos a CPU segura %.0f MHz e depois desce para %.0f MHz%s. É o "
                        "degrau previsto do limite de potência de curto prazo (PL2) para o de longo prazo (PL1), não "
                        "superaquecimento (o contador de limite do Windows ficou em %s). O limite de longo prazo vem do "
                        "perfil térmico da HP, e sem o OMEN Gaming Hub o notebook fica no Padrão. Alavanca: o Modo "
                        "Desempenho da HP do VOLT (experimental), medido A/B no Tune Lab antes de manter."
                        % (early, late, when_pt, lim if lim is not None else "100"))
            else:
                det = L("The CPU clock drops %.0f%% under a long load and Windows reports a firmware or thermal limit. Check "
                        "cooling (vents, stand) and HP's thermal profile." % (100 * (1 - ratio)),
                        "O clock da CPU cai %.0f%% numa carga longa e o Windows indica limite de firmware ou temperatura. "
                        "Confira a refrigeração (saídas de ar, suporte) e o perfil térmico da HP." % (100 * (1 - ratio)))
            out.append(_h_res("PWR-4", sev, value="%.0f > %.0f MHz (%.2f)" % (early, late, ratio), expected=">= 0.85",
                              raw=raw4, evidence=evid, detail=det, fix=hp_fix,
                              gain=_h_gain(L("avg FPS in CPU-heavy games (CS2); sustained CPU clock +5 to 15%",
                                             "FPS médio em jogos pesados de CPU (CS2); clock sustentado da CPU +5 a 15%"),
                                           3, 10, "avg_fps", p=0.6, source="R5 3.2, S2 2.3", note=L(
                                               "Estimated; VOLT measures it A/B (steady state, ABBA) before you keep it.",
                                               "Estimado; o VOLT mede A/B (regime estável, ABBA) antes de você manter."))))
    # PWR-5 HP thermal profile
    model = "%s %s" % (hw.get("model") or "", hw.get("board") or "")
    is_hp = bool(re.search(r"(?i)omen|victus|8BA9", model))
    state = (f.get("catalog_states") or {}).get(hp_ref)
    raw5 = {"model": hw.get("model"), "board": hw.get("board"), "catalog_item": hp_ref, "catalog_state": state}
    if not is_hp:
        out.append(_h_res("PWR-5", "na", raw=raw5, detail=L("Not an HP OMEN/Victus laptop.", "Não é um notebook HP OMEN/Victus.")))
    elif state == "on":
        out.append(_h_res("PWR-5", "info", value=L("set by VOLT", "aplicado pelo VOLT"), raw=raw5, conf="inferred",
                          detail=L("VOLT applied HP Performance mode. The firmware cannot report the mode back, so VOLT "
                                   "trusts its own record; re-apply after a restart, resume or charger change.",
                                   "O VOLT aplicou o Modo Desempenho da HP. O firmware não informa o modo de volta, então o "
                                   "VOLT confia no próprio registro; reaplique depois de reiniciar, voltar da suspensão ou "
                                   "trocar o carregador.")))
    else:
        out.append(_h_unknown("PWR-5", L("HP's thermal profile cannot be read from Windows; without OMEN Gaming Hub it is "
                                         "probably Default. Apply VOLT's HP Performance mode and compare A/B",
                                         "o perfil térmico da HP não pode ser lido pelo Windows; sem o OMEN Gaming Hub ele "
                                         "provavelmente está no Padrão. Aplique o Modo Desempenho da HP do VOLT e compare A/B"),
                              raw5, fix=hp_fix))
    # PWR-6 ACPI thermal zone
    if load.get("tz_static"):
        out.append(_h_res("PWR-6", "na", raw={"tz_static": True, "tz_c": load.get("tz_c")}, detail=L(
            "This laptop's ACPI temperature sensor is fake (stuck at %s C). CPU temperature needs LibreHardwareMonitor."
            % load.get("tz_c"), "O sensor de temperatura ACPI deste notebook é falso (parado em %s C). A temperatura da CPU "
            "precisa do LibreHardwareMonitor." % load.get("tz_c"))))
    else:
        out.append(_h_unknown("PWR-6", L("needs a load test to tell if the ACPI sensor moves",
                                         "precisa de um teste de carga para saber se o sensor ACPI se mexe"),
                              {"tz_static": load.get("tz_static")}))
    return out


def _hc_storage(f, c):
    out = []
    st = f.get("storage") or {}
    drives = st.get("drives") or []
    sysl = str(st.get("system") or "C").upper()[:1]
    d = next((x for x in drives if x.get("system")), None) or next(
        (x for x in drives if str(x.get("letter") or x.get("mount") or "").upper()[:1] == sysl), None)
    hib, rec = _h_num(st.get("hiberfil_bytes")), _h_num(st.get("recycle_bytes"))
    raw1 = {"drive": d, "hiberfil_bytes": hib, "recycle_bytes": rec, "hibernate_type": st.get("hibernate_type")}
    if not d or not d.get("total"):
        out.append(_h_unknown("STO-1", L("system drive not readable", "disco do sistema não foi lido"), raw1))
    else:
        tot, free = float(d["total"]), float(d.get("free") or 0)
        pct, gb = 100.0 * free / tot, free / 1e9
        sev = "critical" if pct < 5 else ("major" if pct < 10 or gb < 20 else ("minor" if pct < 20 or gb < 50 else "ok"))
        wins_en, wins_pt = [], []
        if rec and rec > 1e9:
            wins_en.append("Recycle Bin %.1f GiB" % _h_gib(rec))
            wins_pt.append("Lixeira %.1f GiB" % _h_gib(rec))
        if hib and hib > 1e9:
            wins_en.append("hiberfil.sys %.1f GiB (reduced type keeps Fast Startup and frees about half)" % _h_gib(hib))
            wins_pt.append("hiberfil.sys %.1f GiB (o tipo reduzido mantém a Inicialização Rápida e libera cerca de metade)" % _h_gib(hib))
        after = 100.0 * (free + (rec or 0)) / tot
        evid = L("%s: %.1f GB free of %.0f GB (%.1f%%). %s." % (sysl, gb, tot / 1e9, pct, "; ".join(wins_en) or "no big quick wins"),
                 "%s: %.1f GB livres de %.0f GB (%.1f%%). %s." % (sysl, gb, tot / 1e9, pct, "; ".join(wins_pt) or "sem ganhos rápidos grandes"))
        more = []
        if hib and hib > 1e9:
            more.append(_h_fix("tweak", "hibernate_reduced", L("Hibernation file: reduced", "Arquivo de hibernação: reduzido"), effort=1))
        if sev == "ok":
            out.append(_h_res("STO-1", "ok", value="%.0f%% free" % pct, raw=raw1, evidence=evid,
                              detail=L("Enough free space.", "Espaço livre suficiente.")))
        else:
            out.append(_h_res("STO-1", sev, value="%.1f%% free" % pct, expected=">= 20% and >= 50 GB", raw=raw1, evidence=evid,
                              fix=_h_fix("guide", "recycle_bin", L("Review and empty the Recycle Bin", "Revisar e esvaziar a Lixeira"),
                                         effort=2), more_fixes=more, urgency=0.8,
                              gain=_h_gain(L("free space (does not change FPS)", "espaço livre (não muda FPS)"), 0, 0, "disk",
                                           p=1.0, source="S11 STO-1", note=L("about %.0f%% free after emptying the bin" % after,
                                                                             "cerca de %.0f%% livre depois de esvaziar a lixeira" % after)),
                              detail=L("The SSD is getting full. Full drives write slower and game patches need room. "
                                       "Quick wins: %s. The Recycle Bin is never emptied automatically: review it first."
                                       % ("; ".join(wins_en) or "clean old files"),
                                       "O SSD está enchendo. Disco cheio grava mais devagar e atualizações de jogos precisam "
                                       "de espaço. Ganhos rápidos: %s. A Lixeira nunca é esvaziada automaticamente: revise "
                                       "antes." % ("; ".join(wins_pt) or "limpar arquivos antigos"))))
    # STO-2 NVMe health
    raw2 = {k: (d or {}).get(k) for k in ("model", "bus", "media", "health", "temp_c", "wear_pct", "read_errors")}
    if not d:
        out.append(_h_unknown("STO-2", L("system drive not readable", "disco do sistema não foi lido"), raw2))
    else:
        h, t, w, e = str(d.get("health") or ""), _h_num(d.get("temp_c")), _h_num(d.get("wear_pct")), _h_num(d.get("read_errors"))
        if h and h.lower() not in ("healthy", "ok", "0") or (e or 0) > 0:
            out.append(_h_res("STO-2", "critical", value=h or "errors", raw=raw2, fix=_h_fix(
                "guide", "backup_now", L("Back up now and check the SSD", "Faça backup agora e verifique o SSD"), effort=2),
                detail=L("The SSD reports a health problem or uncorrected errors. Back up your files now.",
                         "O SSD indica problema de saúde ou erros não corrigidos. Faça backup dos seus arquivos agora.")))
        elif t is None and w is None:
            out.append(_h_unknown("STO-2", L("Windows says Healthy, but wear and temperature were not readable",
                                             "o Windows diz Healthy, mas desgaste e temperatura não foram lidos"), raw2))
        else:
            sev = "ok"
            if (w or 0) >= 90 or (t or 0) >= 80:
                sev = "major"
            elif (w or 0) >= 70 or (t or 0) >= 70:
                sev = "minor"
            out.append(_h_res("STO-2", sev, value="wear %s%%, %s C" % (w, t), raw=raw2, detail=L(
                "SSD health is fine." if sev == "ok" else "SSD wear or temperature is high.",
                "Saúde do SSD ok." if sev == "ok" else "Desgaste ou temperatura do SSD alta.")))
    # STO-3 TRIM
    trim = st.get("trim")
    if trim is None:
        out.append(_h_unknown("STO-3", L("TRIM state not readable", "estado do TRIM não foi lido"), {"trim": trim}))
    else:
        out.append(_h_res("STO-3", "ok" if trim else "major", value=trim, expected=True, raw={"trim": trim},
                          fix=None if trim else _h_fix("fix", "trim", L("Turn TRIM on", "Ligar o TRIM"), effort=1),
                          detail=L("TRIM is on." if trim else "TRIM is off: the SSD slows down over time.",
                                   "TRIM ligado." if trim else "TRIM desligado: o SSD fica mais lento com o tempo.")))
    return out


def _h_is_ms(entry):
    s = ("%s %s %s" % (entry.get("name") or "", entry.get("exe") or "", entry.get("publisher") or "")).lower()
    return bool(re.search(r"microsoft|\\windows\\|onedrive|securityhealth|yourphone|crossdevice|msedge|msteams|windowsterminal|gamingapp", s))


def _hc_background(f, c):
    out = []
    st = f.get("startup")
    if st is None:
        out.append(_h_unknown("BG-1", L("startup list not readable", "lista de inicialização não foi lida"), {}))
        out.append(_h_unknown("BG-2", L("startup list not readable", "lista de inicialização não foi lida"), {}))
    else:
        on = [e for e in st if e.get("enabled")]
        third = [e.get("name") for e in on if not _h_is_ms(e)]
        vpn = [n for n in third if re.search(r"(?i)vpn|windscribe|sophos", str(n))]
        n = len(third)
        sev = "ok" if n <= 5 else ("minor" if n <= 10 else "major")
        raw1 = {"enabled_total": len(on), "enabled_third_party": third, "vpn_clients": vpn, "listed": len(st)}
        vpn_en = (" %d of them are VPN clients; start them only when you need them." % len(vpn)) if len(vpn) >= 2 else ""
        vpn_pt = (" %d deles são clientes de VPN; abra só quando precisar." % len(vpn)) if len(vpn) >= 2 else ""
        out.append(_h_res("BG-1", sev, value=n, expected="<= 5", raw=raw1, evidence=L(
            "Enabled at logon (not Microsoft): %s." % ", ".join(third), "Ligados no logon (fora da Microsoft): %s." % ", ".join(third)),
            fix=None if sev == "ok" else _h_fix("fix", "startup", L("Review startup programs", "Revisar programas da "
                                                                    "inicialização"), effort=1),
            detail=L("%d non-Microsoft programs start with Windows.%s" % (n, vpn_en),
                     "%d programas fora da Microsoft abrem com o Windows.%s" % (n, vpn_pt))))
        bad = []
        for e in on:
            nm = "%s %s" % (e.get("name") or "", e.get("exe") or "")
            for key, rx in HEALTH_BLOCKLIST:
                if re.search(rx, nm, re.I):
                    bad.append(e.get("name"))
        raw2 = {"blocked_but_enabled": bad, "blocklist": [k for k, _r in HEALTH_BLOCKLIST]}
        if bad:
            out.append(_h_res("BG-2", "minor", value=bad, raw=raw2, fix=_h_fix("fix", "startup", L(
                "Turn them off at startup again", "Desligar da inicialização de novo"), effort=1), detail=L(
                "These are back at startup although you asked to keep them off: %s." % ", ".join(bad),
                "Estes voltaram para a inicialização, apesar de você ter pedido para ficarem fora: %s." % ", ".join(bad))))
        else:
            out.append(_h_res("BG-2", "ok", raw=raw2, detail=L(
                "Epic, CurseForge, HyperX NGenuity and Teams stay off at startup.",
                "Epic, CurseForge, HyperX NGenuity e Teams continuam fora da inicialização.")))
    # BG-3 background hogs linked to their process
    bg = f.get("background") or {}
    if not bg.get("top_cpu") and not bg.get("top_mem"):
        out.append(_h_unknown("BG-3", L("process sample not available", "amostra de processos não disponível"), {}))
        return out
    by_pid = {}
    for p in (bg.get("top_cpu") or []) + (bg.get("top_mem") or []):
        by_pid.setdefault(p.get("pid"), p)
    svc_pid = dict((s.get("pid"), s) for s in (f.get("services") or {}).values() if s.get("pid"))
    st_exe = {}
    for e in (st or []):
        exe = os.path.basename(str(e.get("exe") or "").replace("\\", "/")).lower()
        if exe:
            st_exe[exe] = e
    skip = {"memcompression", "system", "idle", "registry", "dwm.exe", "explorer.exe", "csrss.exe", "msmpeng.exe",
            "vmmem", "vmmemwsl", "volt", "python.exe", "pythonw.exe", "msedge.exe", "msedgewebview2.exe"}
    hogs = []
    for pid, p in by_pid.items():
        nm = str(p.get("name") or "")
        if nm.lower() in skip:
            continue
        cpu, mem = _h_num(p.get("cpu")) or 0, _h_num(p.get("mem_mb")) or 0
        svc = svc_pid.get(pid)
        ste = st_exe.get(nm.lower())
        if not (cpu >= 3 or (mem >= 700 and (svc or ste))):
            continue
        link_en, link_pt, fix = "", "", None
        if svc:
            link_en = " = service %s (%s)" % (svc.get("name"), svc.get("display"))
            link_pt = " = serviço %s (%s)" % (svc.get("name"), svc.get("display"))
            if svc.get("name") == "DiagTrack":
                fix = _h_fix("tweak", "svc_diagtrack_off", L("Telemetry service (DiagTrack) to manual", "Serviço de "
                                                             "telemetria (DiagTrack) para manual"), effort=1)
            elif svc.get("name") == "HpTouchpointAnalyticsService":
                fix = _h_fix("tweak", "svc_hp_insights_off", L("Disable HP Insights Analytics", "Desativar o HP "
                                                               "Insights Analytics"), effort=1)
        elif ste:
            link_en = " = startup entry '%s'" % ste.get("name")
            link_pt = " = item de inicialização '%s'" % ste.get("name")
            if "onedrive.sync.service" in nm.lower():
                fix = _h_fix("fix", "startup", L("Turn off the 'Microsoft.Lists' startup entry (OneDrive sync service)",
                                                 "Desligar o item 'Microsoft.Lists' da inicialização (serviço de sync do "
                                                 "OneDrive)"), effort=1)
            elif "onedrive" in nm.lower():
                fix = _h_fix("tweak", "onedrive_bandwidth_policy", L("Pause OneDrive while gaming / limit its bandwidth",
                                                                     "Pausar o OneDrive ao jogar / limitar a banda dele"), effort=1)
        elif "officeclicktorun" in nm.lower():
            link_en, link_pt = " = Office updater (usually a passing update)", " = atualizador do Office (normalmente " \
                                                                                 "uma atualização passageira)"
        hogs.append({"name": nm, "pid": pid, "cpu": cpu, "mem_mb": mem, "link_en": link_en, "link_pt": link_pt, "fix": fix})
    hogs.sort(key=lambda h: (-h["cpu"], -h["mem_mb"]))
    raw3 = {"cpu_total": bg.get("cpu_total"), "seconds": bg.get("seconds"),
            "hogs": [{k: h[k] for k in ("name", "pid", "cpu", "mem_mb")} for h in hogs]}
    if not hogs:
        out.append(_h_res("BG-3", "ok", raw=raw3, detail=L("Nothing heavy running in the background.",
                                                           "Nada pesado rodando em segundo plano.")))
    else:
        tot = sum(h["cpu"] for h in hogs)
        lines_en = ["%s (PID %s) %.1f%% CPU, %d MB%s" % (h["name"], h["pid"], h["cpu"], h["mem_mb"], h["link_en"]) for h in hogs]
        lines_pt = ["%s (PID %s) %.1f%% CPU, %d MB%s" % (h["name"], h["pid"], h["cpu"], h["mem_mb"], h["link_pt"]) for h in hogs]
        fixes = []
        for h in hogs:
            if h["fix"] and h["fix"]["ref"] not in [x["ref"] for x in fixes]:
                fixes.append(h["fix"])
        out.append(_h_res("BG-3", "major" if tot >= 25 else "minor", value="%.1f%% CPU" % tot, raw=raw3,
                          evidence=L("; ".join(lines_en) + ". Sample: %s s at idle." % bg.get("seconds"),
                                     "; ".join(lines_pt) + ". Amostra: %s s em repouso." % bg.get("seconds")),
                          fix=fixes[0] if fixes else _h_fix("fix", "startup", L("Review background programs",
                                                                                "Revisar programas em segundo plano"), effort=1),
                          more_fixes=fixes[1:],
                          gain=_h_gain(L("1% low FPS (stutter from background spikes)", "FPS 1% low (engasgos por picos em "
                                         "segundo plano)"), 0, 5, "p1_low", p=0.6, source="R5 4.3"),
                          detail=L("Programs using CPU or RAM while idle: %s." % "; ".join(lines_en),
                                   "Programas usando CPU ou RAM em repouso: %s." % "; ".join(lines_pt))))
    return out


def _hc_security(f, c):
    out = []
    av = f.get("av")
    if av is None:
        out.append(_h_unknown("SEC-1", L("antivirus state not readable", "estado do antivírus não foi lido"), {}))
    else:
        on = [a for a in av if a.get("enabled")]
        third_on = [a for a in on if not a.get("defender")]
        raw = {"products": av}
        names = ", ".join("%s (%s)" % (a.get("name"), "on" if a.get("enabled") else "off") for a in av) or "none"
        if not on:
            out.append(_h_res("SEC-1", "major", value=L("no active antivirus", "nenhum antivírus ativo"), raw=raw, fix=_h_fix(
                "guide", "av_leftovers", L("Turn Microsoft Defender back on", "Religar o Microsoft Defender"), effort=2),
                detail=L("No antivirus is active. Turn Microsoft Defender back on (it costs very little in games).",
                         "Nenhum antivírus ativo. Religue o Microsoft Defender (custa muito pouco nos jogos).")))
        elif len(on) > 1 and third_on:
            out.append(_h_res("SEC-1", "minor", value=names, raw=raw, fix=_h_fix("guide", "av_leftovers", L(
                "Keep one antivirus", "Manter um só antivírus"), effort=2), detail=L(
                "More than one antivirus is active at once (%s); they slow each other and the disk." % names,
                "Mais de um antivírus ativo ao mesmo tempo (%s); um atrapalha o outro e o disco." % names)))
        elif any(a.get("uptodate") is False for a in on):
            out.append(_h_res("SEC-1", "minor", value=names, raw=raw, detail=L("The antivirus definitions are out of date.",
                                                                               "As definições do antivírus estão desatualizadas.")))
        else:
            out.append(_h_res("SEC-1", "ok", value=names, raw=raw, detail=L(
                "One antivirus active and up to date (%s). VPN clients such as Sophos Connect are not antivirus." % names,
                "Um antivírus ativo e atualizado (%s). Clientes de VPN como o Sophos Connect não são antivírus." % names)))
    lo = f.get("leftovers")
    if lo is None:
        out.append(_h_unknown("LEFT-1", L("leftover detector not available", "detector de ajustes antigos indisponível"), {}))
    else:
        found = [x for x in lo if x.get("found")]
        raw = {"found": found, "checked": [x.get("id") for x in lo]}
        if found:
            out.append(_h_res("LEFT-1", "minor", value=[x.get("id") for x in found], raw=raw, fix=_h_fix(
                "fix", "leftovers", L("Restore Windows defaults for old tweaks", "Restaurar o padrão do Windows nos ajustes "
                                      "antigos"), effort=1), evidence=L(
                "; ".join("%s = %s (Windows default %s)" % (x.get("id"), x.get("value"), x.get("default")) for x in found),
                "; ".join("%s = %s (padrão do Windows %s)" % (x.get("id"), x.get("value"), x.get("default")) for x in found)),
                detail=L("Old 'gaming tweaks' are still set (from other tools or old guides). They do not help on Windows "
                         "11 and some hurt latency or stability: %s." % ", ".join(x.get("id") for x in found),
                         "Ajustes 'gamer' antigos continuam aplicados (de outras ferramentas ou guias velhos). Não ajudam no "
                         "Windows 11 e alguns pioram latência ou estabilidade: %s." % ", ".join(x.get("id") for x in found))))
        else:
            out.append(_h_res("LEFT-1", "ok", raw=raw, detail=L("No old tweaks left behind.", "Nenhum ajuste antigo esquecido.")))
    return out


def _hc_firmware(f, c):
    out = []
    hw = f.get("hw") or {}
    board = str(hw.get("board") or "").upper().replace("HP ", "").strip()
    ver, date = hw.get("bios"), hw.get("bios_date")
    ref = HEALTH_REF["bios"].get(board) or {}
    date = date or ref.get("dates", {}).get(ver)
    age = _h_days_since(date)
    raw1 = {"bios": ver, "bios_date": date, "board": board, "latest_known": ref.get("latest_known"), "ref_date": HEALTH_REF["date"]}
    bfix = _h_fix("guide", "bios_update", L("Check HP for a newer BIOS (read the notes first)", "Ver na HP se há BIOS nova "
                                            "(leia as notas antes)"), url=ref.get("url") or "https://support.hp.com/drivers", effort=3)
    if not ver:
        out.append(_h_unknown("FW-1", L("BIOS version not readable", "versão da BIOS não foi lida"), raw1))
    else:
        newer = ref.get("latest_known") and str(ref["latest_known"]) > str(ver)
        if (age is not None and age > 365) or newer:
            out.append(_h_res("FW-1", "minor", value="%s (%s)" % (ver, date), expected=ref.get("latest_known"), raw=raw1, fix=bfix,
                              urgency=0.6, conf="measured" if age is not None else "inferred", detail=L(
                                  "BIOS %s is %s days old%s. Updates bring fixes, not FPS. Some owners reported problems "
                                  "after F.27: read HP's notes, update on AC and never interrupt it." % (
                                      ver, age, (", and HP lists %s" % ref["latest_known"]) if newer else ""),
                                  "A BIOS %s tem %s dias%s. Atualizações trazem correções, não FPS. Alguns donos relataram "
                                  "problemas depois da F.27: leia as notas da HP, atualize na tomada e nunca interrompa." % (
                                      ver, age, (", e a HP lista a %s" % ref["latest_known"]) if newer else ""))))
        else:
            out.append(_h_res("FW-1", "ok", value=ver, raw=raw1, detail=L("BIOS is recent.", "BIOS recente.")))
    vbs = f.get("vbs") or {}
    present = [a for a in (f.get("anticheats") or []) if a.get("present", True) or a.get("declared")]
    acs = [str(a.get("name", "")) for a in present]
    needs = any(a.get("needs_vbs") or str(a.get("id", "")).lower() in ("faceit", "vanguard") for a in present)
    sb = vbs.get("secure_boot")
    raw2 = {"secure_boot": sb, "anticheats": acs}
    if sb is None:
        out.append(_h_unknown("FW-2", L("Secure Boot state not readable", "estado do Secure Boot não foi lido"), raw2))
    else:
        out.append(_h_res("FW-2", "ok" if sb else ("critical" if needs else "major"), value=sb, expected=True, raw=raw2,
                          fix=None if sb else _h_fix("guide", "secure_boot_on", L("Turn Secure Boot on in the BIOS (keep HP "
                                                                                  "keys)", "Ligar o Secure Boot na BIOS (manter "
                                                                                  "as chaves da HP)"), effort=3),
                          detail=L("Secure Boot is on." if sb else "Secure Boot is off. FACEIT, Vanguard and new Call of Duty "
                                   "or Battlefield games refuse to run without it.", "Secure Boot ligado." if sb else
                                   "Secure Boot desligado. FACEIT, Vanguard e os Call of Duty ou Battlefield novos não rodam "
                                   "sem ele.")))
    tpm = vbs.get("tpm")
    tpm_ok = vbs.get("tpm_ready") if vbs.get("tpm_ready") is not None else (
        tpm.get("ready") if isinstance(tpm, dict) else tpm)
    raw3 = {"tpm": tpm, "tpm_ready": vbs.get("tpm_ready"), "tpm_spec": vbs.get("tpm_spec")}
    if tpm_ok is None:
        out.append(_h_unknown("FW-3", L("TPM state not readable", "estado do TPM não foi lido"), raw3))
    else:
        out.append(_h_res("FW-3", "ok" if tpm_ok else ("critical" if needs else "major"), value=tpm, raw=raw3, detail=L(
            "TPM 2.0 ready." if tpm_ok else "TPM is missing or not ready; FACEIT will not run.",
            "TPM 2.0 pronto." if tpm_ok else "TPM ausente ou não pronto; o FACEIT não roda.")))
    ca = vbs.get("uefica2023_status")
    ev = f.get("events") or {}
    k1796 = _h_evk(ev, "secureboot.ids.1796", "tpm_1796")
    raw5 = {"UEFICA2023Status": ca, "event_1796": k1796, "event_1801": _h_evk(ev, "secureboot.ids.1801", "tpm_1801")}
    sfix = _h_fix("guide", "secure_boot_certs", L("Secure Boot 2023 certificates: Windows Update + HP BIOS",
                                                  "Certificados do Secure Boot 2023: Windows Update + BIOS da HP"),
                  url="https://learn.microsoft.com/troubleshoot/windows-client/windows-security/update-secure-boot-certificates",
                  effort=2)
    if k1796:
        out.append(_h_res("FW-5", "major", value="event 1796", raw=raw5, fix=sfix, detail=L(
            "The firmware rejected the new Secure Boot key: a BIOS update is needed.",
            "O firmware recusou a nova chave do Secure Boot: precisa atualizar a BIOS.")))
    elif ca is None:
        out.append(_h_unknown("FW-5", L("UEFICA2023Status not read", "UEFICA2023Status não foi lido"), raw5, fix=sfix))
    elif str(ca).lower() == "updated":
        out.append(_h_res("FW-5", "ok", value=ca, raw=raw5, detail=L("Secure Boot 2023 certificates are installed.",
                                                                     "Certificados do Secure Boot 2023 instalados.")))
    elif str(ca).lower() == "inprogress":
        out.append(_h_res("FW-5", "info", value=ca, raw=raw5, detail=L("Windows is installing the 2023 certificates; restart "
                                                                       "a couple of times.", "O Windows está instalando os "
                                                                       "certificados de 2023; reinicie algumas vezes.")))
    else:
        out.append(_h_res("FW-5", "minor", value=ca, expected="Updated", raw=raw5, fix=sfix, urgency=0.7, detail=L(
            "The 2011 Secure Boot certificates expired in 2026 and the 2023 ones are not installed yet. The PC still boots, "
            "but stops getting boot security updates. Keep Windows Update and the HP BIOS current.",
            "Os certificados do Secure Boot de 2011 venceram em 2026 e os de 2023 ainda não foram instalados. O PC continua "
            "ligando, mas para de receber atualizações de segurança de boot. Mantenha o Windows Update e a BIOS da HP em dia.")))
    return out


def _h_evk(ev, *keys):
    """Event counter by alias (dotted paths allowed). int, len(list) or sum(dict values); None when absent."""
    if not isinstance(ev, dict):
        return None
    for k in keys:
        cur = ev
        for part in k.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur is None:
            continue
        if isinstance(cur, bool):
            return int(cur)
        if isinstance(cur, (int, float)):
            return int(cur)
        if isinstance(cur, list):
            return len(cur)
        if isinstance(cur, dict) and "n" in cur:
            return safe_int(cur.get("n"), 0) or 0
        if isinstance(cur, dict):
            return sum(safe_int(v, 0) or 0 for v in cur.values() if not isinstance(v, (dict, list)))
    return None


def _hc_events(f, c):
    ev = f.get("events")
    ids = ("EVT-1", "EVT-2", "EVT-3", "EVT-4", "EVT-5")
    deep_fix = _h_fix("tool", "scan:deep", L("Run the deep scan", "Rodar a verificação completa"), effort=1)
    if isinstance(ev, dict) and ev.get("ok") is False:
        why = L("event log read failed: %s" % ev.get("error"), "falha ao ler os logs de eventos: %s" % ev.get("error"))
        return [_h_unknown(i, why, {"error": ev.get("error")}, fix=deep_fix) for i in ids]
    if not isinstance(ev, dict):
        why = L("event logs are read only in the deep scan", "os logs de eventos só são lidos na verificação completa") \
            if f.get("tier") != "deep" else L("event log probe returned nothing", "a leitura dos logs não retornou nada")
        return [_h_unknown(i, why, {}, fix=deep_fix) for i in ids]
    out = []
    days = ev.get("days", 30)
    fatal = _h_evk(ev, "whea.fatal", "whea_fatal", "whea_uncorrected") or 0
    corr = _h_evk(ev, "whea.corrected", "whea_corrected") or 0
    sev = "critical" if fatal else ("major" if corr >= 10 else ("minor" if corr else "ok"))
    out.append(_h_res("EVT-1", sev, value={"fatal": fatal, "corrected": corr}, raw={"fatal": fatal, "corrected": corr, "days": days},
                      fix=None if sev == "ok" else _h_fix("guide", "whea_errors", L("Undo any undervolt/overclock, update "
                                                                                     "BIOS", "Desfazer undervolt/overclock, "
                                                                                     "atualizar a BIOS"), effort=2),
                      detail=L("No hardware errors in %s days." % days if sev == "ok" else
                               "Windows logged hardware errors (WHEA): %d fatal, %d corrected in %s days." % (fatal, corr, days),
                               "Nenhum erro de hardware em %s dias." % days if sev == "ok" else
                               "O Windows registrou erros de hardware (WHEA): %d fatais, %d corrigidos em %s dias." % (fatal, corr, days))))
    codes = []

    def _code(v):
        try:
            if v is None or v == "" or v == 0:
                return None
            return int(v, 16) if isinstance(v, str) and not v.isdigit() else int(v)
        except (TypeError, ValueError):
            return None
    k41 = ev.get("kp41")
    k41_events = k41.get("events") if isinstance(k41, dict) else (k41 if isinstance(k41, list) else [])
    k41_events = [k for k in (k41_events or []) if isinstance(k, dict)]
    for k in k41_events:
        cd = _code(k.get("bugcheck_hex") or k.get("bugcheck"))
        if cd:
            codes.append(cd)
    bc = ev.get("bugcheck") if isinstance(ev.get("bugcheck"), dict) else {}
    for b in (bc.get("events") or ev.get("bugchecks") or []):
        cd = _code(b.get("code") or b.get("bugcheck_hex") or b.get("bugcheck")) if isinstance(b, dict) else _code(b)
        if cd and cd not in codes:
            codes.append(cd)
    forced = len([k for k in k41_events if not _code(k.get("bugcheck")) and (k.get("forced_off") or
                                                                              safe_int(k.get("power_button"), 0))])
    dirty = len([k for k in k41_events if not _code(k.get("bugcheck")) and not k.get("forced_off")
                 and not safe_int(k.get("power_button"), 0)])
    wer = _h_evk(ev, "bugcheck", "wer_1001", "bluescreens") or 0
    n_crash = max(len(codes), wer)
    sev = "critical" if n_crash >= 3 else ("major" if n_crash else ("minor" if dirty else ("info" if forced else "ok")))
    hexes = ", ".join("0x%X" % x for x in codes[:6])
    out.append(_h_res("EVT-2", sev, value=n_crash, raw={"bugcheck_codes": codes, "forced_off": forced, "unexplained_41": dirty,
                                                       "wer_1001": wer, "days": days},
                      fix=None if sev in ("ok", "info") else _h_fix("guide", "bsod_help", L("Look up the stop codes",
                                                                                             "Pesquisar os códigos de parada"), effort=2),
                      detail=L("No blue screens in %s days." % days if sev == "ok" else
                               "Only forced power-offs (power button), no crash." if sev == "info" else
                               "%d unexpected restart(s) without a blue screen (hang or power loss)." % dirty if sev == "minor" else
                               "%d blue screen(s) in %s days: %s (0x116 = GPU driver timeout, 0x124 = hardware error, "
                               "0x133 = DPC watchdog)." % (n_crash, days, hexes or "codes not read"),
                               "Nenhuma tela azul em %s dias." % days if sev == "ok" else
                               "Só desligamentos forçados (botão), nenhum travamento." if sev == "info" else
                               "%d reinício(s) inesperado(s) sem tela azul (travamento ou queda de energia)." % dirty
                               if sev == "minor" else
                               "%d tela(s) azul(is) em %s dias: %s (0x116 = tempo esgotado do driver de vídeo, 0x124 = erro "
                               "de hardware, 0x133 = DPC watchdog)." % (n_crash, days, hexes or "códigos não lidos"))))
    tdr = (_h_evk(ev, "tdr", "tdr_4101", "display_4101") or 0) + (_h_evk(ev, "nvlddmkm") or 0)
    gpu_bc = [x for x in codes if x in (0x116, 0x117)]
    sev = "critical" if gpu_bc else ("major" if tdr >= 3 else ("minor" if tdr else "ok"))
    out.append(_h_res("EVT-3", sev, value=tdr, raw={"tdr": tdr, "gpu_bugchecks": gpu_bc, "days": days},
                      fix=None if sev == "ok" else _h_fix("guide", "nvidia_driver", L("Clean driver install; undo GPU "
                                                                                      "overclock", "Instalação limpa do driver; "
                                                                                      "desfazer overclock da GPU"), effort=2),
                      detail=L("No GPU driver resets." if sev == "ok" else "The GPU driver crashed and recovered %d time(s) "
                               "in %s days." % (tdr, days), "Nenhum reinício do driver de vídeo." if sev == "ok" else
                               "O driver de vídeo travou e se recuperou %d vez(es) em %s dias." % (tdr, days))))
    disk = _h_evk(ev, "disk", "disk_errors") or 0
    disk += _h_evk(ev, "ntfs", "ntfs_errors") or 0
    disk += _h_evk(ev, "nvme", "stornvme") or 0
    out.append(_h_res("EVT-4", "major" if disk else "ok", value=disk, raw={"disk_events": disk, "days": days},
                      fix=_h_fix("guide", "backup_now", L("Back up and check the SSD", "Fazer backup e verificar o SSD"),
                                 effort=2) if disk else None,
                      detail=L("No disk or file system errors." if not disk else "%d disk or file system errors in %s days: "
                               "back up and check the SSD." % (disk, days), "Nenhum erro de disco ou sistema de arquivos."
                               if not disk else "%d erros de disco ou sistema de arquivos em %s dias: faça backup e "
                               "verifique o SSD." % (disk, days))))
    apps = ev.get("app_crashes")
    if isinstance(apps, list):
        conv = {}
        for x in apps:
            if isinstance(x, dict):
                nm = x.get("exe") or x.get("name") or x.get("app")
                if nm:
                    conv[str(nm)] = conv.get(str(nm), 0) + (safe_int(x.get("n") or x.get("count"), 1) or 1)
        apps = conv
    apps = apps if isinstance(apps, dict) else {}
    rep = dict((k, v) for k, v in apps.items() if (safe_int(v, 0) or 0) >= 3)
    out.append(_h_res("EVT-5", "minor" if rep else "ok", value=rep or None, raw={"app_crashes": apps, "days": days},
                      detail=L("Repeated crashes: %s." % ", ".join("%s x%s" % kv for kv in rep.items()) if rep else
                               "No game crashing repeatedly.", "Travamentos repetidos: %s." % ", ".join(
                                   "%s x%s" % kv for kv in rep.items()) if rep else "Nenhum jogo travando repetidamente.")))
    return out


HEALTH_CHECK_FUNCS = [
    (("RAM-1", "RAM-2", "RAM-3", "RAM-4"), _hc_memory),
    (("GPU-1", "GPU-2", "GPU-3", "GPU-4", "GPU-5", "GPU-6"), _hc_gpu),
    (("DSP-1", "DSP-2", "DSP-3", "DSP-4"), _hc_display),
    (("WIN-1", "WIN-2", "WIN-4", "WIN-5", "WIN-6", "WIN-7", "WIN-8", "WIN-9"), _hc_windows),
    (("PWR-1", "PWR-2", "PWR-4", "PWR-5", "PWR-6"), _hc_power),
    (("STO-1", "STO-2", "STO-3"), _hc_storage),
    (("BG-1", "BG-2", "BG-3"), _hc_background),
    (("SEC-1", "LEFT-1"), _hc_security),
    (("FW-1", "FW-2", "FW-3", "FW-5"), _hc_firmware),
    (("EVT-1", "EVT-2", "EVT-3", "EVT-4", "EVT-5"), _hc_events),
]


# ---------------------------------------------------------------------------
# Evaluation, ranking, verdict
# ---------------------------------------------------------------------------

def _h_catalog_index():
    ok, items, _e = _h_call("cat_items")
    idx = {}
    for it in (items or []) if ok else []:
        if isinstance(it, dict) and it.get("id"):
            idx[it["id"]] = it
    return idx


def health_hp_perf_ref(cidx):
    """Catalog id of VOLT's own "HP Performance mode" item (B2), whatever exact id it got."""
    for k in HEALTH_HP_PERF_IDS:
        if k in cidx:
            return k
    for k in cidx:
        if "hp" in k.lower() and "perf" in k.lower():
            return k
    return HEALTH_HP_PERF_IDS[0]


def health_evaluate(facts, cidx=None):
    """facts -> list of check results (one per id in HEALTH_CHECK_FUNCS). A crashing check becomes 'error'."""
    cidx = _h_catalog_index() if cidx is None else cidx
    ctx = {"cat": cidx, "hp_ref": health_hp_perf_ref(cidx)}
    out = []
    for ids, fn in HEALTH_CHECK_FUNCS:
        try:
            res = fn(facts, ctx)
            got = set(r["id"] for r in res)
            out.extend(res)
            for i in ids:
                if i not in got:
                    out.append(_h_unknown(i, L("check produced no result", "o item não produziu resultado"), {}))
        except Exception as e:
            log_exc("health check %s" % fn.__name__)
            for i in ids:
                r = _h_res(i, "error", raw={"exception": str(e)}, reason=L("check failed: %s" % e, "falha no item: %s" % e))
                out.append(r)
    for r in out:
        for fx in [r.get("fix")] + list(r.get("more_fixes") or []):
            if fx and fx.get("kind") == "tweak":
                fx["linked"] = fx.get("ref") in cidx
                item = cidx.get(fx.get("ref")) or {}
                if item.get("measured"):
                    r["measured"] = item["measured"]
    return out


HEALTH_METRIC_LABEL = {"avg_fps": L("avg FPS", "FPS médio"), "p1_low": L("1% low FPS", "FPS 1% low"),
                       "latency": L("latency", "latência"), "cpu_sustained_mhz": L("sustained CPU clock", "clock sustentado")}


def _h_gain_short(g, measured=None):
    if measured and measured.get("delta_pct") is not None:
        return L("measured %+.1f%% on your PC" % measured["delta_pct"], "medido %+.1f%% no seu PC" % measured["delta_pct"])
    if not g:
        return L("gain not estimated", "ganho não estimado")
    if g.get("metric") in ("security", "disk") or (not g.get("low") and not g.get("high")):
        return g.get("note") or g.get("param")
    m = HEALTH_METRIC_LABEL.get(g.get("metric"), L(g.get("metric") or ""))
    return L("estimated %s to %s%% %s" % (g["low"], g["high"], m["en"]), "estimado %s a %s%% de %s" % (
        g["low"], g["high"], m["pt"]))


def _h_gain_text(g, measured=None):
    if measured and measured.get("delta_pct") is not None:
        return ("measured", L("Measured on your PC: %+.1f%% %s (CI %s to %s, n=%s, %s)" % (
            measured["delta_pct"], measured.get("metric", ""), measured.get("ci_low"), measured.get("ci_high"),
            measured.get("n"), measured.get("method", "A/B")), "Medido no seu PC: %+.1f%% %s (IC %s a %s, n=%s, %s)" % (
            measured["delta_pct"], measured.get("metric", ""), measured.get("ci_low"), measured.get("ci_high"),
            measured.get("n"), measured.get("method", "A/B"))))
    if not g:
        return ("none", L("Gain not estimated", "Ganho não estimado"))
    if g.get("metric") in ("security", "disk") or (not g.get("low") and not g.get("high")):
        note = g.get("note") or L("")
        return ("estimated", L("%s: %s" % (g["param"]["en"], note.get("en", "")), "%s: %s" % (g["param"]["pt"], note.get("pt", ""))))
    return ("estimated", L("Estimated %s to %s%% %s (from reviews and literature, not measured on your PC yet)" % (
        g["low"], g["high"], g["param"]["en"]), "Estimado %s a %s%% em %s (de reviews e literatura, ainda não medido no "
        "seu PC)" % (g["low"], g["high"], g["param"]["pt"])))


def health_top_actions(checks, limit=6):
    """Decision first: biggest lever first. lever = p * mid(gain) (or a fixed urgency for security/housekeeping),
    divided by an effort penalty. One action per fix target."""
    best = {}
    for r in checks:
        if r.get("severity") not in ("minor", "major", "critical") or not r.get("fix") or r.get("no_top"):
            continue
        fx, g, meas = r["fix"], r.get("gain"), r.get("measured")
        conf = HEALTH_CONF_FACTOR.get(r.get("confidence"), 0.7)
        if meas and meas.get("delta_pct") is not None:
            lever = max(0.0, float(meas["delta_pct"]))
        elif g and (g.get("high") or g.get("low")):
            lever = float(g.get("p") or 1.0) * (float(g.get("low") or 0) + float(g.get("high") or 0)) / 2.0
        elif r.get("urgency"):
            lever = float(r["urgency"])
        else:
            lever = r.get("weight", 1) * HEALTH_SEV_FACTOR[r["severity"]] * conf / 3.0
        if r.get("urgency"):
            lever = max(lever, float(r["urgency"]))
        effort = int(fx.get("effort") or 2)
        rank = lever / (1.0 + 0.25 * (effort - 1))
        basis, gtxt = _h_gain_text(g, meas)
        act = {"check": r["id"], "title": fx["label"], "why": r.get("detail"), "param": (g or {}).get("param") or r["title"],
               "gain": gtxt, "gain_short": _h_gain_short(g, meas), "basis": basis, "gain_range": {k: (g or {}).get(k) for k in ("low", "high", "unit", "metric", "p")},
               "effort": effort, "effort_label": HEALTH_EFFORT.get(effort), "kind": fx["kind"], "ref": fx["ref"],
               "url": fx.get("url"), "severity": r["severity"], "lever": round(lever, 2), "rank": round(rank, 2),
               "linked": fx.get("linked")}
        key = (fx["kind"], fx["ref"])
        if key not in best or best[key]["rank"] < act["rank"]:
            best[key] = act
    acts = sorted(best.values(), key=lambda a: (-a["rank"], a["check"]))[:limit]
    for i, a in enumerate(acts):
        a["order"] = i + 1
    return acts


def health_verdict(score, top):
    tot, cov = score.get("total"), score.get("coverage_pct")
    if tot is None:
        return L("Not enough data for a score yet.", "Ainda não há dados suficientes para uma nota.")
    band = score.get("band_label") or L("")
    en = "Score %d/100 (%s), %s%% of checks measured." % (tot, band["en"], cov)
    pt = "Nota %d/100 (%s), %s%% dos itens medidos." % (tot, band["pt"], cov)
    if score.get("capped_at"):
        en += " Capped at %d by a critical item." % score["capped_at"]
        pt += " Limitada a %d por um item crítico." % score["capped_at"]
    if top:
        a = top[0]
        en += " Biggest lever: %s, %s." % (a["title"]["en"], a["gain_short"]["en"])
        pt += " Maior alavanca: %s, %s." % (a["title"]["pt"], a["gain_short"]["pt"])
    else:
        en += " Nothing important to fix."
        pt += " Nada importante para corrigir."
    if cov is not None and cov < 60:
        en += " Provisional: many checks need the deep scan or a load test."
        pt += " Provisório: muitos itens precisam da verificação completa ou de um teste de carga."
    return L(en, pt)


# ---------------------------------------------------------------------------
# Orchestration and persistence
# ---------------------------------------------------------------------------

def health_full_scan(job, opts=None):
    """Job function: quick tier always, deep tier when opts.deep. Saves and returns the Scan (ARCHITECTURE 5)."""
    opts = dict(opts or {})
    t0 = time.time()
    job_progress(job, 2, L("Starting the scan", "Iniciando a verificação"))
    facts = health_collect(job, opts)
    if job_cancelled(job):
        return None
    job_progress(job, 92, L("Judging the results", "Avaliando os resultados"))
    cidx = _h_catalog_index()
    checks = health_evaluate(facts, cidx)
    score = health_score(checks)
    top = health_top_actions(checks)
    scan = {"version": APP_VERSION, "schema": "volt3.scan.1", "when": now_iso(),
            "demo": bool(DEMO or facts.get("source") == "demo"), "dry": bool(DRY_RUN), "tier": facts.get("tier"),
            "took_s": round(time.time() - t0, 1), "hw": facts.get("hw") or {}, "checks": checks, "facts": facts,
            "score": score, "verdict": health_verdict(score, top), "top_actions": top, "ref_date": HEALTH_REF["date"],
            "errors": facts.get("errors") or []}
    try:
        scan["file"] = _h_save(scan)
    except Exception as e:
        log_exc("health save")
        scan["errors"].append({"section": "save", "error": str(e)})
    emit("scan", health_summary(scan))
    log("scan done: score %s, coverage %s%%, %s checks" % (score.get("total"), score.get("coverage_pct"), len(checks)))
    job_progress(job, 100, L("Scan done", "Verificação concluída"))
    return scan


def _h_hist_path():
    return os.path.join(PATHS["scans"], "history.json")


def _h_save(scan):
    folder = PATHS["scans"]
    os.makedirs(folder, exist_ok=True)
    name = "scan_%s.json" % ts_compact()
    n = 1
    while os.path.exists(os.path.join(folder, name)):
        n += 1
        name = "scan_%s_%d.json" % (ts_compact(), n)
    scan["file"] = name
    write_json(os.path.join(folder, name), scan)
    write_json(os.path.join(folder, "latest.json"), scan)
    hist = read_json(_h_hist_path(), {"items": []}) or {"items": []}
    items = [i for i in hist.get("items", []) if isinstance(i, dict)]
    s = health_summary(scan)
    s["file"] = name
    items.insert(0, s)
    keep, drop = items[:30], items[30:]
    for it in drop:
        try:
            p = os.path.join(folder, os.path.basename(str(it.get("file") or "")))
            if p.endswith(".json") and os.path.basename(p).startswith("scan_") and os.path.exists(p):
                os.remove(p)
        except OSError:
            pass
    write_json(_h_hist_path(), {"items": keep})
    return name


def health_summary(scan):
    """Small summary for /api/state, the report bundle and the history index."""
    if not scan:
        return None
    sc = scan.get("score") or {}
    checks = scan.get("checks") or []
    top = (scan.get("top_actions") or [None])[0]
    return {"when": scan.get("when"), "file": scan.get("file"), "tier": scan.get("tier"), "demo": scan.get("demo"),
            "total": sc.get("total"), "band": sc.get("band"), "band_label": sc.get("band_label"),
            "coverage_pct": sc.get("coverage_pct"), "capped_at": sc.get("capped_at"), "by_cat": sc.get("by_cat"),
            "verdict": scan.get("verdict"),
            "fails": [c["id"] for c in checks if c.get("severity") in ("major", "critical")],
            "warns": [c["id"] for c in checks if c.get("severity") == "minor"],
            "unknown": [c["id"] for c in checks if c.get("severity") in ("unknown", "error")],
            "top_action": {"title": top["title"], "gain": top["gain"], "ref": top["ref"], "kind": top["kind"]} if top else None}


def scan_latest():
    """Latest saved Scan or None."""
    s = read_json(os.path.join(PATHS["scans"], "latest.json"), None)
    return s if isinstance(s, dict) and s.get("checks") is not None else None


def scan_history():
    """History index, newest first: [{when, file, total, band, coverage_pct, fails, warns, ...}]."""
    h = read_json(_h_hist_path(), {"items": []}) or {}
    return [i for i in h.get("items", []) if isinstance(i, dict)]


def health_scan_load(name):
    """A saved scan by file name from the history index (opaque name, never a path)."""
    base = os.path.basename(str(name or ""))
    if not re.match(r"^scan_[0-9_]+\.json$", base):
        return None
    return read_json(os.path.join(PATHS["scans"], base), None)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _h_req_body(req):
    b = getattr(req, "body", None)
    return b if isinstance(b, dict) else {}


def _h_req_query(req):
    q = getattr(req, "query", None)
    return q if isinstance(q, dict) else {}


@route("POST", "/api/scan")
def api_health_scan(req):
    body = _h_req_body(req)
    raw = body.get("opts") if isinstance(body.get("opts"), dict) else body
    opts = {"deep": bool(raw.get("deep"))}
    if raw.get("cpu_load_s") is not None:
        opts["cpu_load_s"] = int(clamp(safe_int(raw.get("cpu_load_s"), 0) or 0, 0, 300))
    if raw.get("source") in ("auto", "demo", "probes"):
        opts["source"] = raw["source"]
    title = L("Deep scan", "Verificação completa") if opts["deep"] else L("Quick scan", "Verificação rápida")
    return job_submit("scan", title, health_full_scan, opts)


@route("GET", "/api/scan/latest")
def api_health_scan_latest(req):
    s = scan_latest()
    if s is None:
        return {"empty": True, "message": L("No scan yet. Run one from the Health page.",
                                            "Nenhuma verificação ainda. Rode uma na página Saúde.")}
    return s


@route("GET", "/api/scan/history")
def api_health_scan_history(req):
    q = _h_req_query(req)
    if q.get("file"):
        s = health_scan_load(q.get("file"))
        if s is None:
            raise ApiError(404, L("Scan not found", "Verificação não encontrada"))
        return s
    return {"items": scan_history()}


