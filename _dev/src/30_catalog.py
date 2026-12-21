# ===========================================================================
# MODULE 30_catalog.py
# ===========================================================================
# -*- coding: utf-8 -*-
# MODULE 30_catalog.py  [B2]
# The unified catalog of changes: declarative specs (DECISIONS.md section 1 and 7 verdicts: AUTO / OFFER / NO / GUIDE),
# the engine that reads the real state of every item from Windows, the U1 item model for the UI, apply / revert
# through the journal (25), measurements recorded on items, the plan apply route.

CAT_MEAS_FILE = os.path.join(PATHS["journal"], "measurements.json")
CAT_SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
CAT_PERFEPP = "36687f9e-e3a5-4dbf-b1dc-15eb381c6863"
CAT_PERFEPP1 = "36687f9e-e3a5-4dbf-b1dc-15eb381c6864"
CAT_PROCMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
CAT_PROCMIN1 = "893dee8e-2bef-41e0-89c6-b55d0929964d"
CAT_SCHEME_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
CAT_SCHEME_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
CAT_SCHEME_ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
CAT_DXSETTINGS = "DirectXUserGlobalSettings"
CAT_VERDICT_ORDER = {"AUTO": 0, "OFFER": 1, "GUIDE": 2, "NO": 3}
CAT_CONF = {"measured": 1.3, "documented": 1.0, "strong": 1.0, "mixed": 0.8, "community": 0.6, "weak": 0.5, "placebo": 0.0}
CAT_METRIC_NAMES = {
    "low1_fps": ("1% low FPS", "1% low de FPS"), "avg_fps": ("average FPS", "FPS médio"),
    "cpu_sustained_clock": ("sustained CPU clock", "clock sustentado da CPU"), "pc_latency_ms": ("PC latency", "latência do PC"),
    "frametime_ms": ("frame pacing", "ritmo dos quadros"), "disk_free_gb": ("free disk space", "espaço livre em disco"),
    "background_ram_cpu": ("background RAM/CPU", "RAM/CPU em segundo plano"), "which_gpu": ("GPU used by the game", "GPU usada pelo jogo"),
    "sleep_precision_ms": ("timer precision", "precisão do timer"), "nic_latency_us": ("network card wake time", "tempo de despertar da placa de rede"),
    "stability": ("stability", "estabilidade"), "desktop_feel": ("desktop feel", "sensação na área de trabalho"),
    "upload_queue_ms": ("lag while uploading", "lag durante uploads"), "gpu_power_w": ("GPU power limit", "limite de potência da GPU"),
    "temps_c": ("temperatures", "temperaturas"), "aim_consistency": ("cursor consistency", "consistência do cursor"),
}
# UI area chips (ui/index.html area_* keys)
CAT_AREA_KEYS = {"power": "energia", "games": "jogos", "input": "entrada", "timer": "timer", "network": "rede",
                 "visual": "visual", "system": "sistema", "services": "servicos", "gpu": "gpu", "displays": "telas",
                 "storage": "armazenamento", "startup": "inicializacao", "security": "seguranca", "laptop": "energia",
                 "cpu": "cpu"}
_CAT_CTX = {"t": 0.0, "ctx": None}
_CAT_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Spec builders (also used by 35_fixes for dynamic items)
# ---------------------------------------------------------------------------

def cat_spec(**kw):
    s = {"id": None, "area": "system", "verdict": "OFFER", "kind": "change", "family": None, "dynamic": False,
         "title": L(""), "what": L(""), "param": L(""), "why": L(""), "ops": [], "evidence": cat_ev("weak"),
         "expected": cat_exp(None, None, None, "", "estimate", L("")), "measurable": "in_session",
         "risk": cat_risk("none", L("")), "needs": cat_needs(), "conflicts": [], "anticheat": None,
         "anticheat_gate": False, "impact": 1, "auto_safe": False, "profiles": [], "applicable": None,
         "no_reason": None, "guide": None, "temporary": False, "experimental": False, "state_hook": None,
         "extra": {}, "hidden_unless": None}
    s.update(kw)
    if s["kind"] == "change" and s["verdict"] == "GUIDE":
        s["kind"] = "guide"
    if s["verdict"] == "NO":
        s["kind"] = "no"
    s["auto_safe"] = bool(s["verdict"] == "AUTO" and s["risk"]["level"] in ("none", "low"))
    return s


def cat_op_reg(hive, path, name, value, rtype=4, accept_absent=False, stock=None, allow_delete_banned=False):
    op = {"hive": hive, "path": path, "name": name, "rtype": rtype}
    if stock is not None:
        op["stock"] = stock
    if allow_delete_banned:
        op["allow_delete_banned"] = True
    return {"kind": "reg", "op": op, "target": {"exists": True, "value": value, "type": rtype},
            "accept": [{"exists": False}] if accept_absent else []}


def cat_op_reg_del(hive, path, name, allow_delete_banned=False):
    op = {"hive": hive, "path": path, "name": name}
    if allow_delete_banned:
        op["allow_delete_banned"] = True
    return {"kind": "reg", "op": op, "target": {"exists": False}, "accept": []}


def cat_op_pair(hive, path, name, pair, value):
    return {"kind": "reg_pair", "op": {"hive": hive, "path": path, "name": name, "pair": pair}, "target": str(value), "accept": []}


def cat_op_token(hive, path, name, token):
    return {"kind": "reg_token", "op": {"hive": hive, "path": path, "name": name, "token": token}, "target": True, "accept": []}


def cat_op_power(setting, value, alias=None, sub=CAT_SUB_PROCESSOR):
    return {"kind": "power_index", "op": {"scheme": "active", "sub": sub, "setting": setting, "ac": True,
                                          "alias": "SUB_PROCESSOR", "alias_setting": alias or setting},
            "target": int(value), "accept": []}


def cat_op_overlay(key):
    return {"kind": "power_overlay", "op": {}, "target": key, "accept": []}


def cat_op_service(name, start, stop=True):
    t = {"start": start}
    if stop and start == "disabled":
        t["running"] = False
    return {"kind": "service", "op": {"name": name}, "target": t, "accept": []}


def cat_op_startup(sid, name=None):
    return {"kind": "startup", "op": {"id": sid, "name": name}, "target": {"enabled": False}, "accept": []}


def cat_op_hiber(enabled, htype=None):
    t = {"enabled": bool(enabled)}
    if enabled:
        t["type"] = htype or "full"
    return {"kind": "hiberfile", "op": {}, "target": t, "accept": []}


def cat_op_bcd_delete(name):
    return {"kind": "bcd", "op": {"name": name}, "target": {"present": False}, "accept": []}


def cat_ev(level, *sources):
    return {"level": level, "sources": [{"title": t, "url": u} for t, u in sources]}


def cat_exp(metric, low, high, unit, basis, note):
    return {"metric": metric, "low": low, "high": high, "unit": unit, "basis": basis, "note": note,
            "low_pct": low if unit == "%" else None, "high_pct": high if unit == "%" else None}


def cat_risk(level, text):
    return {"level": level, "text": text}


def cat_needs(admin=False, reboot=False, relogin=False, ac_power=False):
    return {"admin": bool(admin), "reboot": bool(reboot), "relogin": bool(relogin), "ac_power": bool(ac_power)}


# Frequently used sources
_S_SLIDER = ("Microsoft Learn, Customize the Windows performance power slider", "https://learn.microsoft.com/windows-hardware/customize/desktop/customize-power-slider")
_S_MODERNSTANDBY = ("Microsoft Learn, Power policy settings (Modern Standby allows only Balanced-derived plans)", "https://learn.microsoft.com/windows/win32/power/power-policy-settings")
_S_WINDOWED = ("Microsoft Support, Optimizations for windowed games", "https://support.microsoft.com/en-us/topic/3f006843-2c7e-4ed0-9a5e-f9389e535952")
_S_DXBLOG = ("Microsoft DirectX blog, Updates in Graphics and Gaming", "https://devblogs.microsoft.com/directx/updates-in-graphics-and-gaming/")
_S_GAMEMODE = ("Microsoft Learn, Windows 11 settings reference (AutoGameModeEnabled)", "https://learn.microsoft.com/windows/apps/develop/settings/settings-windows-11")
_S_GAMEMODE_TEST = ("WindowsForum, Game Mode test on i7-13700H + RTX 4060 laptop (2026)", "https://windowsforum.com/news/windows-11-game-mode-raises-1-lows-not-average-fps.437707/")
_S_HAGS_PCGH = ("PC Games Hardware, HAGS benchmark", "https://www.pcgameshardware.de/Windows-Software-277633/Specials/HAGS-Benchmark-Test-1352947/")
_S_HAGS_CAPS = ("Microsoft Learn, D3DKMT_WDDM_2_7_CAPS", "https://learn.microsoft.com/windows-hardware/drivers/ddi/d3dkmdt/ns-d3dkmdt-d3dkmt_wddm_2_7_caps")
_S_FG = ("Nixxes support, DLSS Frame Generation requires HAGS", "https://support.nixxes.com/hc/en-us/articles/48432027293971-How-to-use-DLSS-Frame-Generation")
_S_TIMEBEGIN = ("Microsoft Learn, timeBeginPeriod", "https://learn.microsoft.com/windows/win32/api/timeapi/nf-timeapi-timebeginperiod")
_S_SETPROCINFO = ("Microsoft Learn, SetProcessInformation", "https://learn.microsoft.com/windows/win32/api/processthreadsapi/nf-processthreadsapi-setprocessinformation")
_S_TIMERRES = ("valleyofdoom, TimerResolution", "https://github.com/valleyofdoom/TimerResolution")
_S_DAWSON = ("Bruce Dawson, Windows Timer Resolution: The Great Rule Change", "https://randomascii.wordpress.com/2020/10/04/windows-timer-resolution-the-great-rule-change")
_S_PPM = ("Microsoft Learn, Processor power management options", "https://learn.microsoft.com/windows-hardware/customize/power-settings/configure-processor-power-management-options")
_S_EPP = ("Microsoft Learn, PerfEnergyPreference", "https://learn.microsoft.com/windows-hardware/customize/power-settings/options-for-perf-state-engine-perfenergypreference")
_S_PCORE = ("Microsoft Q&A, PROCTHROTTLEMAX1 applies to P-cores", "https://learn.microsoft.com/en-us/answers/a/7044889")
_S_VRR = ("ElevenForum, Variable refresh rate for games", "https://www.elevenforum.com/t/enable-or-disable-variable-refresh-rate-for-games-in-windows-11.12052")
_S_ONEDRIVE = ("Microsoft Learn, OneDrive group policies", "https://learn.microsoft.com/sharepoint/use-group-policy")
_S_PCTUNING = ("valleyofdoom, PC-Tuning", "https://github.com/valleyofdoom/PC-Tuning")
_S_MMCSS = ("Microsoft Learn, Multimedia Class Scheduler Service", "https://learn.microsoft.com/windows/win32/procthread/multimedia-class-scheduler-service")
_S_NETTHROTTLE = ("djdallmann, NetworkThrottlingIndex research", "https://github.com/djdallmann/GamingPCSetup/blob/master/CONTENT/RESEARCH/NETWORK/README.md")
_S_BCD = ("Microsoft Learn, BCDEdit /set", "https://learn.microsoft.com/windows-hardware/drivers/devtest/bcdedit--set")
_S_QPC = ("Microsoft Learn, Acquiring high-resolution time stamps", "https://learn.microsoft.com/windows/win32/sysinfo/acquiring-high-resolution-time-stamps")
_S_HVCI_TH = ("Tom's Hardware, VBS on RTX 4090 / i9-13900K", "https://www.tomshardware.com/news/windows-vbs-harms-performance-rtx-4090")
_S_HVCI_MS = ("Microsoft Learn, Memory integrity enablement", "https://learn.microsoft.com/windows-hardware/design/device-experiences/oem-hvci-enablement")
_S_FACEIT = ("FACEIT, Windows security requirements", "https://support.faceit.com/hc/en-us/articles/23117181142556")
_S_VANGUARD = ("Riot Games, Vanguard security requirements", "https://support.riotgames.com/en-us/riot/performance/vanguard-security-requirements")
_S_SPECTRE = ("Microsoft Security blog, Spectre/Meltdown performance", "https://www.microsoft.com/security/blog/2018/01/09/understanding-the-performance-impact-of-spectre-and-meltdown-mitigations-on-windows-system")
_S_IOT_SVC = ("Microsoft Learn, services guidance (Windows IoT Enterprise)", "https://learn.microsoft.com/windows/iot/iot-enterprise/optimize/services")
_S_HPWMI = ("Linux kernel hp-wmi (board 8BA9 support)", "https://raw.githubusercontent.com/torvalds/linux/master/drivers/platform/x86/hp/hp-wmi.c")
_S_HPFORUM = ("HP forum, RTX 4060 laptop at 80 W without OMEN Hub", "https://h30434.www3.hp.com/t5/Gaming-Notebooks/RTX-4060-Laptop-Power-Limit-Voltage-Issue-in-Performance/m-p/9474246")
_S_HPDRIVERS = ("HP drivers for OMEN 16-wd0000", "https://support.hp.com/us-en/drivers/omen-by-hp-16.1-inch-gaming-laptop-pc-16-wd0000/2101566660")
_S_CROSSGPU = ("Microsoft Learn, cross-adapter resources in a hybrid system", "https://learn.microsoft.com/windows-hardware/drivers/display/using-cross-adapter-resources-in-a-hybrid-system")
_S_NVDRV = ("NVIDIA driver downloads", "https://www.nvidia.com/Download/index.aspx")
_S_NVAPP = ("NVIDIA App", "https://www.nvidia.com/en-us/software/nvidia-app/")
_S_DDU = ("Display Driver Uninstaller (Wagnardsoft)", "https://www.wagnardsoft.com/")
_S_SECBOOT = ("Microsoft Learn, update Secure Boot certificates", "https://learn.microsoft.com/troubleshoot/windows-client/windows-security/update-secure-boot-certificates")
_S_WAVEFORM = ("Waveform bufferbloat test", "https://www.waveform.com/tools/bufferbloat")
_S_ATK = ("ATK HUB (VXE / ATK mouse web driver)", "https://www.atk.store/pages/atk-hub")
_S_PRESENTMON = ("PresentMon releases", "https://github.com/GameTechDev/PresentMon/releases")


# ---------------------------------------------------------------------------
# Static catalog (DECISIONS.md section 1 + 7). Built per call so texts can use the facts in ctx.
# ---------------------------------------------------------------------------

def cat_static_specs(ctx):
    S = []
    hib = ctx.get("hibernate") or {}
    hib_gb = (hib.get("size") or 0) / 1e9
    full_gb = hib_gb * (2 if hib.get("type") == "reduced" else 1)
    nic = ctx.get("nic") or {}
    hz_hi = [d for d in ctx.get("displays") or [] if (safe_int(d.get("max_hz")) or 0) >= 120]

    # ---------------- AUTO ----------------
    S.append(cat_spec(
        id="power_mode_best", area="power", verdict="AUTO", impact=7,
        title=L("Windows power mode: Best performance (on the charger)", "Modo de energia do Windows: Melhor desempenho (na tomada)"),
        what=L("Keeps the Balanced plan and sets the power mode slider to 'Best performance' for when the laptop is plugged in.",
               "Mantém o plano Equilibrado e coloca o seletor de modo de energia em 'Melhor desempenho' para quando o notebook está na tomada."),
        param=L("CPU power limits and boost behavior chosen by HP and Intel for each mode", "Limites de potência e boost da CPU que a HP e a Intel definem para cada modo"),
        why=L("On laptops the slider carries the manufacturer's performance settings. It only exists on Balanced-based plans, which is why VOLT never switches to High or Ultimate.",
              "Em notebooks o seletor carrega os ajustes de desempenho do fabricante. Ele só existe em planos baseados no Equilibrado, por isso o VOLT nunca troca para Alto desempenho ou Desempenho máximo."),
        ops=[cat_op_overlay("best_performance")],
        evidence=cat_ev("documented", _S_SLIDER, ("Hardware Canucks, laptop power mode testing", "https://hardwarecanucks.com/?p=77698")),
        expected=cat_exp("cpu_sustained_clock", 0, 15, "%", "literature",
                         L("Depends on what HP mapped to the mode. Measure with Tune Lab to know on your PC.",
                           "Depende do que a HP associou ao modo. Meça no Tune Lab para saber no seu PC.")),
        measurable="in_session", risk=cat_risk("none", L("A bit more heat and fan noise under load.", "Um pouco mais de calor e ventoinha sob carga.")),
        needs=cat_needs(admin=False, ac_power=True), profiles=["recommended", "competitive"],
        applicable=lambda c: (bool(c.get("balanced_family")), L("Your active plan is not Balanced-based, so Windows hides the power mode slider.",
                                                                "Seu plano ativo não é baseado no Equilibrado, então o Windows esconde o seletor de modo de energia."))))
    S.append(cat_spec(
        id="windowed_opt", area="games", verdict="AUTO", impact=5,
        title=L("Optimizations for windowed games", "Otimizações para jogos em janela"),
        what=L("Turns on the Windows setting that moves DX10/DX11 games in windowed or borderless mode to the faster flip presentation model.",
               "Liga a opção do Windows que passa jogos DX10/DX11 em janela ou sem borda para o modelo de apresentação flip, que é mais rápido."),
        param=L("How finished frames reach the screen in borderless games", "Como os quadros prontos chegam à tela em jogos sem borda"),
        why=L("CS2, Deadlock and Rocket League use DX11. Microsoft says this significantly lowers latency in borderless mode and enables VRR / Auto HDR there.",
              "CS2, Deadlock e Rocket League usam DX11. A Microsoft diz que isso reduz bastante a latência no modo sem borda e libera VRR / Auto HDR nesse modo."),
        ops=[cat_op_pair("HKCU", JR_GPU_PREF_PATH, CAT_DXSETTINGS, "SwapEffectUpgradeEnable", "1")],
        evidence=cat_ev("documented", _S_WINDOWED, _S_DXBLOG),
        expected=cat_exp("pc_latency_ms", 0, None, "ms", "literature",
                         L("Microsoft gives no number. Real only when you play borderless; verify with a PresentMon capture.",
                           "A Microsoft não dá número. Vale quando você joga sem borda; confira com uma captura do PresentMon.")),
        measurable="needs_game_capture", risk=cat_risk("none", L("Takes effect the next time the game starts.", "Vale a partir da próxima vez que o jogo abrir.")),
        profiles=["recommended", "competitive"], extra={"restart_game": True}))
    S.append(cat_spec(
        id="game_mode_on", area="games", verdict="AUTO", impact=3,
        title=L("Game Mode on", "Modo de Jogo ligado"),
        what=L("Makes sure Game Mode is on. It is on by default; VOLT only writes if something turned it off.",
               "Garante que o Modo de Jogo está ligado. Ele vem ligado; o VOLT só escreve se algo desligou."),
        param=L("Priority for the game over background work and update restarts", "Prioridade do jogo sobre tarefas em segundo plano e reinícios de atualização"),
        why=L("Helps most when background apps are busy (your scan saw about 20% CPU used by OneDrive, Office and telemetry at idle).",
              "Ajuda mais quando há apps ocupados em segundo plano (sua verificação viu cerca de 20% de CPU usados por OneDrive, Office e telemetria parado)."),
        ops=[cat_op_reg("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1, accept_absent=True)],
        evidence=cat_ev("mixed", _S_GAMEMODE, _S_GAMEMODE_TEST),
        expected=cat_exp("low1_fps", 0, 8.6, "%", "literature",
                         L("One 2026 test on a similar laptop (i7-13700H + RTX 4060): CS2 1% low +8.6%, average +0.7%. Weak evidence (runs not alternated).",
                           "Um teste de 2026 num notebook parecido (i7-13700H + RTX 4060): 1% low no CS2 +8,6%, média +0,7%. Evidência fraca (rodadas não alternadas).")),
        measurable="needs_game_capture", risk=cat_risk("none", L("Windows default.", "Padrão do Windows.")),
        profiles=["recommended", "competitive"]))
    S.append(cat_spec(
        id="hags_on", area="gpu", verdict="AUTO", impact=3, state_hook="hags",
        title=L("Hardware-accelerated GPU scheduling (HAGS)", "Agendamento de GPU acelerado por hardware (HAGS)"),
        what=L("Lets the GPU manage its own work queue. VOLT reads the real state from the driver and only writes if it is supported and off.",
               "Deixa a própria GPU organizar a fila de trabalho. O VOLT lê o estado real no driver e só escreve se for suportado e estiver desligado."),
        param=L("GPU work scheduling (required for DLSS Frame Generation)", "Agendamento de trabalho da GPU (exigido pelo DLSS Frame Generation)"),
        why=L("Small or no FPS change in most games, but DLSS Frame Generation on RTX 40 needs it.",
              "Pouca ou nenhuma mudança de FPS na maioria dos jogos, mas o DLSS Frame Generation das RTX 40 precisa dele."),
        ops=[cat_op_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2)],
        evidence=cat_ev("mixed", _S_HAGS_PCGH, _S_FG, _S_HAGS_CAPS),
        expected=cat_exp("avg_fps", 0, 4, "%", "literature", L("Up to about 4% in one title, others within noise.", "Até cerca de 4% em um jogo, os outros dentro do ruído.")),
        measurable="needs_reboot", risk=cat_risk("low", L("Some capture setups (OBS) had problems with it. Needs a restart.",
                                                           "Algumas configurações de captura (OBS) tiveram problemas. Pede reinício.")),
        needs=cat_needs(admin=True, reboot=True), profiles=["recommended", "competitive"],
        applicable=lambda c: ((c.get("hags") or {}).get("supported", True) is not False,
                              L("The driver says this GPU does not support it.", "O driver diz que esta GPU não suporta."))))
    S.append(cat_spec(
        id="gamebar_bg_recording_off", area="games", verdict="AUTO", impact=3,
        title=L("Game Bar background recording off", "Gravação em segundo plano da Game Bar desligada"),
        what=L("Turns off 'Record what happened' (the only Game Bar capture setting that costs FPS). Off by default; VOLT writes only if it is on.",
               "Desliga 'Gravar o que aconteceu' (a única opção de captura da Game Bar que custa FPS). Vem desligada; o VOLT só escreve se estiver ligada."),
        param=L("Continuous video encoding while you play", "Gravação de vídeo contínua enquanto você joga"),
        why=L("When on, the GPU encoder, VRAM and disk work all the time during games.", "Quando ligada, o codificador da GPU, a VRAM e o disco trabalham o tempo todo nos jogos."),
        ops=[cat_op_reg("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "HistoricalCaptureEnabled", 0, accept_absent=True)],
        evidence=cat_ev("weak", ("ElevenForum, background recording", "https://www.elevenforum.com/")),
        expected=cat_exp("avg_fps", 0, 3, "%", "estimate", L("Only if it was on.", "Só se estava ligada.")),
        measurable="needs_game_capture", risk=cat_risk("none", L("You lose the instant replay of the last minutes.", "Você perde o replay instantâneo dos últimos minutos.")),
        profiles=["recommended", "competitive"]))
    S.append(cat_spec(
        id="svc_diagtrack_off", area="services", verdict="AUTO", impact=3,
        title=L("Telemetry service (DiagTrack) off", "Serviço de telemetria (DiagTrack) desligado"),
        what=L("Sets 'Connected User Experiences and Telemetry' to Disabled and stops it.", "Coloca 'Experiências do Usuário Conectado e Telemetria' em Desativado e para o serviço."),
        param=L("Background CPU use", "Uso de CPU em segundo plano"),
        why=L("Telemetry that runs in the background (it used about 5.5% CPU in the 30/09 sample; check its svchost in your latest scan). Windows Update keeps working.", "Telemetria que roda em segundo plano (usou cerca de 5,5% de CPU na amostra de 30/09; confira o svchost dela na verificação mais recente). O Windows Update continua funcionando."),
        ops=[cat_op_service("DiagTrack", "disabled")],
        evidence=cat_ev("measured", _S_IOT_SVC),
        expected=cat_exp("background_ram_cpu", None, None, "", "exact", L("Frees the CPU this service uses at idle (5.5% on 30/09).", "Libera a CPU que esse serviço usa em repouso (5,5% em 30/09).")),
        measurable="exact", risk=cat_risk("low", L("Windows Insider needs it; some report Xbox achievements need it.",
                                                   "O Windows Insider precisa dele; há relatos de que conquistas do Xbox precisam.")),
        needs=cat_needs(admin=True), profiles=["recommended", "competitive"],
        applicable=lambda c: ((c.get("services") or {}).get("DiagTrack", {}).get("exists") is not False,
                              L("Service not present.", "Serviço não existe aqui."))))
    S.append(cat_spec(
        id="svc_hp_insights_off", area="laptop", verdict="AUTO", impact=2,
        title=L("HP Insights Analytics off", "HP Insights Analytics desligado"),
        what=L("Disables and stops HP's telemetry service (HpTouchpointAnalyticsService).", "Desativa e para o serviço de telemetria da HP (HpTouchpointAnalyticsService)."),
        param=L("Background CPU use after boot", "Uso de CPU em segundo plano depois de ligar"),
        why=L("HP telemetry only, nothing you use depends on it. HP forum users saw CPU spikes and stutter from it. HP System Event Utility (Fn keys) is kept.",
              "Só telemetria da HP, nada que você usa depende dele. Usuários no fórum da HP viram picos de CPU e travadas por causa dele. O HP System Event Utility (teclas Fn) é mantido."),
        ops=[cat_op_service("HpTouchpointAnalyticsService", "disabled")],
        evidence=cat_ev("documented", ("HP forum, insights process spiking CPU", "https://h30434.www3.hp.com/t5/Desktop-Operating-Systems-and-Recovery/insights-processinfo-is-spiking-cpu-and-causing-stuttering/m-p/9092660")),
        expected=cat_exp("background_ram_cpu", None, None, "", "exact", L("Removes one always-running service.", "Remove um serviço que fica sempre rodando.")),
        measurable="exact", risk=cat_risk("none", L("Windows Update may bring it back; VOLT re-checks every scan.", "O Windows Update pode trazer de volta; o VOLT confere a cada verificação.")),
        needs=cat_needs(admin=True), profiles=["recommended", "competitive"],
        applicable=lambda c: ((c.get("services") or {}).get("HpTouchpointAnalyticsService", {}).get("exists") is True,
                              L("HP Insights Analytics is not installed.", "O HP Insights Analytics não está instalado."))))

    # ---------------- OFFER ----------------
    S.append(cat_spec(
        id="timer_res_pin", area="timer", verdict="OFFER", impact=2, temporary=True,
        title=L("Pin a 0.5 ms timer while VOLT is open", "Fixar o timer em 0,5 ms enquanto o VOLT estiver aberto"),
        what=L("A tiny helper asks Windows for a 0.5 ms timer and opts out of the Windows 11 rule that ignores hidden windows. It stops when VOLT closes.",
               "Um ajudante pequeno pede ao Windows um timer de 0,5 ms e sai da regra do Windows 11 que ignora janelas escondidas. Para quando o VOLT fecha."),
        param=L("Timer resolution (Sleep precision), 15.6 ms by default", "Resolução do timer (precisão do Sleep), 15,6 ms por padrão"),
        why=L("Since Windows 10 2004 each program gets only what it asks for. It reaches games only together with 'Global timer requests' or in games that do not ask themselves. Measure first.",
              "Desde o Windows 10 2004 cada programa só recebe o que pede. Só chega aos jogos junto com 'Pedidos de timer globais' ou em jogos que não pedem sozinhos. Meça antes."),
        ops=[{"kind": "timer_pin", "op": {}, "target": {"pinned": True}, "accept": []}],
        evidence=cat_ev("documented", _S_TIMEBEGIN, _S_SETPROCINFO, _S_DAWSON),
        expected=cat_exp("sleep_precision_ms", 15.6, 0.5, "ms", "exact",
                         L("Your scan: Sleep(1) took 12.6 ms on average (p99 21.4 ms). FPS effect depends on the game.",
                           "Sua verificação: Sleep(1) levou 12,6 ms em média (p99 21,4 ms). O efeito no FPS depende do jogo.")),
        measurable="in_session", risk=cat_risk("low", L("More power use while it runs; only on the charger.", "Gasta mais energia enquanto roda; só na tomada.")),
        needs=cat_needs(ac_power=True), conflicts=[], profiles=["competitive"],
        applicable=lambda c: (c.get("on_ac") is not False, L("Plug in the charger: this only runs on AC.", "Ligue o carregador: isto só roda na tomada."))))
    S.append(cat_spec(
        id="timer_global", area="timer", verdict="OFFER", impact=2,
        title=L("Global timer requests", "Pedidos de timer globais"),
        what=L("Makes the finest timer any program asks for apply to the whole system again (the pre-2020 behavior). Pairs with the 0.5 ms pin.",
               "Faz o timer mais fino que qualquer programa pedir valer para o sistema todo de novo (como era antes de 2020). Faz par com o timer fixo de 0,5 ms."),
        param=L("Timer resolution seen by games that do not ask for one", "Resolução do timer vista por jogos que não pedem uma"),
        why=L("Helps sleep-based frame limiters in games that do not request a timer. Community finding, not a Microsoft setting.",
              "Ajuda limitadores de FPS baseados em Sleep em jogos que não pedem timer. Descoberta da comunidade, não é configuração da Microsoft."),
        ops=[cat_op_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel", "GlobalTimerResolutionRequests", 1)],
        evidence=cat_ev("community", _S_TIMERRES, _S_DAWSON),
        expected=cat_exp("frametime_ms", 0, None, "%", "estimate",
                         L("No reliable FPS number. Its tool author says it is for debugging. Measure with Tune Lab.",
                           "Sem número confiável de FPS. O autor da ferramenta diz que é para depuração. Meça no Tune Lab.")),
        measurable="needs_reboot", risk=cat_risk("low", L("Higher power draw whenever any app (browser, Discord) asks for a fine timer.",
                                                           "Mais consumo de energia sempre que algum app (navegador, Discord) pedir um timer fino.")),
        needs=cat_needs(admin=True, reboot=True), profiles=["competitive"]))
    if ctx.get("hybrid_cpu"):
        epp_ops = [cat_op_power(CAT_PERFEPP1, 0, "PERFEPP1"), cat_op_power(CAT_PROCMIN1, 100, "PROCTHROTTLEMIN1")]
    else:
        epp_ops = [cat_op_power(CAT_PERFEPP, 0, "PERFEPP"), cat_op_power(CAT_PROCMIN, 100, "PROCTHROTTLEMIN")]
    S.append(cat_spec(
        id="cpu_epp_p", area="power", verdict="OFFER", impact=2,
        title=L("P-cores: maximum performance preference (charger only)", "Núcleos P: preferência de desempenho máximo (só na tomada)"),
        what=L("On the active plan, for AC only: energy preference 0 (performance) and minimum state 100% on the performance cores (the '1' aliases on hybrid Intel CPUs). Battery values are untouched.",
               "No plano ativo, só para a tomada: preferência de energia 0 (desempenho) e estado mínimo 100% nos núcleos de desempenho (os apelidos '1' das CPUs Intel híbridas). Os valores da bateria não mudam."),
        param=L("How fast the P-cores ramp up and how low they idle", "Quão rápido os núcleos P aceleram e quanto baixam parados"),
        why=L("Intel's hardware already retunes every millisecond, so the gain is unproven. On a laptop the extra idle heat is shared with the GPU. Only worth keeping if Tune Lab shows a gain.",
              "O hardware da Intel já reajusta a cada milissegundo, então o ganho não é comprovado. No notebook o calor extra parado é dividido com a GPU. Só vale manter se o Tune Lab mostrar ganho."),
        ops=epp_ops, evidence=cat_ev("weak", _S_PPM, _S_EPP, _S_PCORE),
        expected=cat_exp("frametime_ms", 0, None, "%", "estimate", L("No gaming measurement found. A/B on your PC is the only answer.",
                                                                       "Nenhuma medição em jogos encontrada. Só o A/B no seu PC responde.")),
        measurable="in_session", risk=cat_risk("low", L("More heat and fan at idle on the charger; can even cost GPU boost.",
                                                         "Mais calor e ventoinha parado na tomada; pode até tirar boost da GPU.")),
        needs=cat_needs(admin=True), profiles=[]))
    if hib.get("enabled") or ctx.get("journal_items", {}).get("hibernate_reduced") or ctx.get("journal_items", {}).get("hibernate_off"):
        S.append(cat_spec(
            id="hibernate_reduced", area="storage", verdict="OFFER", impact=4, conflicts=["hibernate_off"],
            title=L("Smaller hibernation file (keeps Fast Startup)", "Arquivo de hibernação menor (mantém a Inicialização rápida)"),
            what=L("Switches hiberfil.sys from full to reduced (about half the size). Fast Startup keeps working; Hibernate from the power menu goes away.",
                   "Troca o hiberfil.sys de completo para reduzido (cerca de metade do tamanho). A Inicialização rápida continua; a opção Hibernar do menu some."),
            param=L("Disk space used by hiberfil.sys", "Espaço em disco usado pelo hiberfil.sys"),
            why=L("Your disk is 87.5% full. This frees space without touching anything you use daily.",
                  "Seu disco está 87,5% cheio. Isso libera espaço sem mexer em nada que você usa no dia a dia."),
            ops=[cat_op_hiber(True, "reduced")], evidence=cat_ev("documented", ("Microsoft Learn, powercfg /hibernate", "https://learn.microsoft.com/windows-hardware/design/device-experiences/powercfg-command-line-options")),
            expected=cat_exp("disk_free_gb", round(full_gb / 2, 1), round(full_gb / 2, 1), "GB", "exact",
                             L("Frees about %.1f GB." % (full_gb / 2), "Libera cerca de %s GB." % ("%.1f" % (full_gb / 2)).replace(".", ","))),
            measurable="exact", risk=cat_risk("low", L("At critical battery the laptop shuts down instead of hibernating (open work is lost).",
                                                       "Com a bateria crítica o notebook desliga em vez de hibernar (trabalho aberto se perde).")),
            needs=cat_needs(admin=True), profiles=[],
            applicable=lambda c: ((c.get("hibernate") or {}).get("type") != "reduced" or bool(c.get("journal_items", {}).get("hibernate_reduced")),
                                  L("Already reduced.", "Já está reduzido."))))
        S.append(cat_spec(
            id="hibernate_off", area="storage", verdict="OFFER", impact=3, conflicts=["hibernate_reduced"],
            title=L("Hibernation off", "Hibernação desligada"),
            what=L("Deletes hiberfil.sys (powercfg /hibernate off). Hibernate and Fast Startup both go away.",
                   "Apaga o hiberfil.sys (powercfg /hibernate off). Some a Hibernação e a Inicialização rápida."),
            param=L("Disk space used by hiberfil.sys", "Espaço em disco usado pelo hiberfil.sys"),
            why=L("Frees the whole file. Prefer the reduced option unless you need every gigabyte.",
                  "Libera o arquivo inteiro. Prefira a opção reduzida, a menos que precise de cada gigabyte."),
            ops=[cat_op_hiber(False)], evidence=cat_ev("documented", ("Microsoft Learn, powercfg /hibernate", "https://learn.microsoft.com/windows-hardware/design/device-experiences/powercfg-command-line-options")),
            expected=cat_exp("disk_free_gb", round(hib_gb, 1), round(hib_gb, 1), "GB", "exact",
                             L("Frees about %.1f GB." % hib_gb, "Libera cerca de %s GB." % ("%.1f" % hib_gb).replace(".", ","))),
            measurable="exact", risk=cat_risk("low", L("Slower cold boot (no Fast Startup); no hibernate on critical battery.",
                                                       "Boot a frio mais lento (sem Inicialização rápida); sem hibernar com bateria crítica.")),
            needs=cat_needs(admin=True), profiles=[]))
    S.append(cat_spec(
        id="vrr_optimize", area="displays", verdict="OFFER", impact=2,
        title=L("Variable refresh rate for games (Windows)", "Taxa de atualização variável para jogos (Windows)"),
        what=L("Turns on the Windows VRR option for DX11 fullscreen games that lack native VRR support. It does not override G-SYNC.",
               "Liga a opção de VRR do Windows para jogos DX11 em tela cheia sem suporte próprio. Não substitui o G-SYNC."),
        param=L("Tearing and stutter below the refresh rate", "Rasgos e engasgos abaixo da taxa de atualização"),
        why=L("Only matters with a VRR (G-SYNC / FreeSync) screen.", "Só faz diferença com tela VRR (G-SYNC / FreeSync)."),
        ops=[cat_op_pair("HKCU", JR_GPU_PREF_PATH, CAT_DXSETTINGS, "VRROptimizeEnable", "1")],
        evidence=cat_ev("documented", _S_VRR),
        expected=cat_exp("frametime_ms", None, None, "", "estimate", L("Smoother motion when FPS is below the refresh rate.", "Movimento mais suave quando o FPS fica abaixo da taxa da tela.")),
        measurable="needs_game_capture", risk=cat_risk("none", L("Takes effect the next time the game starts.", "Vale a partir da próxima vez que o jogo abrir.")),
        profiles=["competitive"], extra={"restart_game": True},
        applicable=lambda c: (bool(c.get("vrr")), L("VOLT could not confirm a VRR display.", "O VOLT não confirmou uma tela com VRR."))))
    S.append(cat_spec(
        id="mouse_epp_off", area="input", verdict="OFFER", impact=1,
        title=L("Enhance pointer precision off", "Aumentar precisão do ponteiro desligado"),
        what=L("Turns off Windows mouse acceleration live (no sign-out needed).", "Desliga a aceleração do mouse do Windows na hora (sem precisar sair da conta)."),
        param=L("Cursor movement on the desktop and in menus", "Movimento do cursor na área de trabalho e em menus"),
        why=L("No effect in CS2 or Valorant (they read raw input). It only makes desktop and menu aim match your hand.",
              "Sem efeito no CS2 ou Valorant (eles leem o mouse direto). Só deixa a mira na área de trabalho e nos menus igual ao movimento da mão."),
        ops=[{"kind": "mouse_epp", "op": {}, "target": False, "accept": []}],
        evidence=cat_ev("documented", ("csdb.gg, CS2 raw input", "https://csdb.gg/does-cs2-have-raw-input/")),
        expected=cat_exp("aim_consistency", None, None, "", "exact", L("Not a performance change.", "Não é mudança de desempenho.")),
        measurable="not_performance", risk=cat_risk("none", L("The cursor feels slower at first on the desktop.", "O cursor parece mais lento no começo na área de trabalho.")),
        profiles=["competitive"]))
    nic_vals = nic.get("values") or {}
    nic_ops = [{"kind": "nic_prop", "op": {"keyword": kw, "nic": nic.get("nic")}, "target": "0", "accept": []}
               for kw in ("*EEE", "EnableGreenEthernet", "AdvancedEEE") if nic_vals.get(kw) not in (None, "")]
    S.append(cat_spec(
        id="realtek_eee_off", area="network", verdict="OFFER", impact=1,
        title=L("Network card power saving off (Energy Efficient Ethernet)", "Economia de energia da placa de rede desligada (Energy Efficient Ethernet)"),
        what=L("Turns off Energy Efficient Ethernet and Green Ethernet on the wired adapter.", "Desliga o Energy Efficient Ethernet e o Green Ethernet no adaptador com fio."),
        param=L("Link sleep between packets", "Hibernação do link entre pacotes"),
        why=L("The wake cost is microseconds (under 1% of your 2 ms ping). The real reason is robustness: some router and card pairs drop or stall with EEE.",
              "O custo de acordar é de microssegundos (menos de 1% do seu ping de 2 ms). O motivo real é robustez: alguns pares de roteador e placa travam ou caem com EEE."),
        ops=nic_ops, evidence=cat_ev("documented", ("Microsoft Learn, standardized NIC keywords", "https://learn.microsoft.com/windows-hardware/drivers/network/standardized-inf-keywords-for-power-management")),
        expected=cat_exp("nic_latency_us", 0, 16, "us", "literature", L("About 16 microseconds per wake. Not perceptible; this is about link stability.",
                                                                          "Cerca de 16 microssegundos por despertar. Imperceptível; é sobre estabilidade do link.")),
        measurable="not_performance", risk=cat_risk("low", L("The network drops for a few seconds when applied. Never apply during a match.",
                                                             "A rede cai por alguns segundos ao aplicar. Nunca aplique no meio de uma partida.")),
        needs=cat_needs(admin=True), profiles=["competitive"],
        applicable=lambda c: (bool(nic_ops) and bool((c.get("nic") or {}).get("realtek")),
                              L("No wired Realtek adapter with these options was found.", "Nenhum adaptador Realtek com fio com essas opções foi encontrado."))))
    S.append(cat_spec(
        id="onedrive_bandwidth_policy", area="network", verdict="OFFER", impact=2,
        title=L("OneDrive uploads yield to other traffic", "Uploads do OneDrive cedem espaço ao resto da rede"),
        what=L("Sets the OneDrive policy that throttles uploads automatically when other traffic needs the line (LEDBAT style).",
               "Liga a política do OneDrive que reduz os uploads automaticamente quando o resto da rede precisa da linha (estilo LEDBAT)."),
        param=L("Lag spikes while OneDrive uploads during a match", "Picos de lag quando o OneDrive faz upload durante a partida"),
        why=L("Uploads fill the router queue and add lag to every packet (bufferbloat). This keeps OneDrive polite without turning it off.",
              "Uploads enchem a fila do roteador e somam lag a todo pacote (bufferbloat). Isso deixa o OneDrive educado sem desligar."),
        ops=[cat_op_reg("HKLM", r"SOFTWARE\Policies\Microsoft\OneDrive", "EnableAutomaticUploadBandwidthManagement", 1)],
        evidence=cat_ev("documented", _S_ONEDRIVE),
        expected=cat_exp("upload_queue_ms", None, None, "ms", "estimate", L("Size depends on your line's bufferbloat (run the network test).",
                                                                              "O tamanho depende do bufferbloat da sua linha (rode o teste de rede).")),
        measurable="in_session", risk=cat_risk("none", L("OneDrive settings may show 'managed by your organization'.", "As configurações do OneDrive podem mostrar 'gerenciado pela sua organização'.")),
        needs=cat_needs(admin=True), profiles=["competitive"],
        applicable=lambda c: (bool(c.get("onedrive")), L("OneDrive not found.", "OneDrive não encontrado."))))
    S.append(cat_spec(
        id="visual_fx_performance", area="visual", verdict="OFFER", impact=1,
        title=L("Lighter desktop effects", "Efeitos da área de trabalho mais leves"),
        what=L("Turns off transparency, window minimize animation and taskbar animations.", "Desliga transparência, animação de minimizar janelas e animações da barra de tarefas."),
        param=L("Desktop responsiveness feel", "Sensação de resposta da área de trabalho"),
        why=L("Desktop feel only. No effect while a game owns the screen.", "Só a sensação na área de trabalho. Sem efeito com o jogo em tela."),
        ops=[cat_op_reg("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "EnableTransparency", 0),
             cat_op_reg("HKCU", r"Control Panel\Desktop\WindowMetrics", "MinAnimate", "0", 1),
             cat_op_reg("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarAnimations", 0),
             cat_op_reg("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects", "VisualFXSetting", 3)],
        evidence=cat_ev("weak", _S_PCTUNING),
        expected=cat_exp("desktop_feel", None, None, "", "estimate", L("Not a gaming change.", "Não é mudança para jogos.")),
        measurable="not_performance", risk=cat_risk("none", L("Plainer look. Sign out and back in to see all of it.", "Visual mais simples. Saia e entre de novo na conta para ver tudo.")),
        needs=cat_needs(relogin=True), profiles=[]))
    S.append(cat_spec(
        id="mpo_off", area="displays", verdict="OFFER", impact=0,
        title=L("Multiplane overlay (MPO) off, troubleshooting only", "Multiplane overlay (MPO) desligado, só para resolver problemas"),
        what=L("Disables MPO in the graphics driver stack.", "Desativa o MPO na pilha do driver gráfico."),
        param=L("Flicker or black screens in some setups", "Tremulação ou telas pretas em algumas configurações"),
        why=L("Only for flicker or black-screen problems. MPO enables the lowest latency flip modes, so keep it unless you have that problem.",
              "Só para problemas de tremulação ou tela preta. O MPO libera os modos de menor latência, então mantenha se não tiver esse problema."),
        ops=[cat_op_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "DisableOverlays", 1)],
        evidence=cat_ev("mixed", ("Sage Infinity, MPO FAQ", "https://sageinfinity.github.io/docs/FAQ/mpo")),
        expected=cat_exp("stability", None, None, "", "estimate", L("Fixes flicker for some; can break VRR for others.", "Resolve tremulação para alguns; pode quebrar o VRR para outros.")),
        measurable="needs_reboot", risk=cat_risk("medium", L("Can break VRR and low latency presentation.", "Pode quebrar o VRR e a apresentação de baixa latência.")),
        needs=cat_needs(admin=True, reboot=True), profiles=[]))
    S.append(cat_spec(
        id="gamedvr_full_off", area="games", verdict="OFFER", impact=1,
        title=L("Game Bar capture fully off", "Captura da Game Bar totalmente desligada"),
        what=L("Turns off Game DVR and app capture for your user (no machine policy, so Settings is not locked).",
               "Desliga o Game DVR e a captura de apps no seu usuário (sem política de máquina, então as Configurações não ficam bloqueadas)."),
        param=L("Game Bar recording features", "Recursos de gravação da Game Bar"),
        why=L("Usually no FPS gain: background recording is what costs, and the AUTO item already handles it. Game Bar itself still registers games for Game Mode.",
              "Normalmente sem ganho de FPS: o que custa é a gravação em segundo plano, que o item AUTO já resolve. A Game Bar continua registrando jogos para o Modo de Jogo."),
        ops=[cat_op_reg("HKCU", r"System\GameConfigStore", "GameDVR_Enabled", 0),
             cat_op_reg("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0)],
        evidence=cat_ev("weak", _S_PCTUNING),
        expected=cat_exp("avg_fps", 0, 0, "%", "estimate", L("About zero when background recording is already off.", "Perto de zero com a gravação em segundo plano já desligada.")),
        measurable="needs_game_capture", risk=cat_risk("low", L("The Game Bar record button grays out.", "O botão de gravar da Game Bar fica cinza.")),
        profiles=[]))
    S.append(cat_spec(
        id="hvci_off", area="security", verdict="OFFER", impact=4, anticheat_gate=True,
        title=L("Memory integrity (HVCI) off", "Integridade de memória (HVCI) desligada"),
        what=L("Turns off Memory integrity (Core isolation). VBS keeps running.", "Desliga a Integridade de memória (Isolamento de núcleo). O VBS continua rodando."),
        param=L("CPU overhead of kernel code checks", "Custo de CPU da verificação de código do kernel"),
        why=L("The biggest Windows-side lever in CPU-bound games, but a security trade-off, and FACEIT / Vanguard require it on.",
              "A maior alavanca do lado do Windows em jogos limitados pela CPU, mas é uma troca de segurança, e FACEIT / Vanguard exigem ligado."),
        ops=[cat_op_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity", "Enabled", 0, stock=1)],
        evidence=cat_ev("mixed", _S_HVCI_TH, _S_HVCI_MS),
        expected=cat_exp("avg_fps", 0, 5, "%", "literature", L("About 5% average at 1080p on a 13900K, up to 10% in the worst game; lower on CPUs with MBEC.",
                                                                 "Cerca de 5% de média em 1080p num 13900K, até 10% no pior jogo; menos em CPUs com MBEC.")),
        measurable="needs_reboot", risk=cat_risk("medium", L("Less protection against malicious drivers. Windows Security will warn.",
                                                              "Menos proteção contra drivers maliciosos. A Segurança do Windows vai avisar.")),
        anticheat=L("FACEIT and Vanguard require it on.", "FACEIT e Vanguard exigem ligado."),
        needs=cat_needs(admin=True, reboot=True), profiles=[]))
    S.append(cat_spec(
        id="hp_perf_mode", area="laptop", verdict="OFFER", impact=6, experimental=True,
        title=L("HP Performance mode (experimental)", "Modo Desempenho da HP (experimental)"),
        what=L("Sets HP's thermal profile to Performance and turns on custom GPU power (cTGP) and Dynamic Boost through HP's own BIOS interface (Windows' built-in ACPI WMI, no extra driver).",
               "Coloca o perfil térmico da HP em Desempenho e liga a potência extra da GPU (cTGP) e o Dynamic Boost pela interface de BIOS da própria HP (WMI do ACPI do Windows, sem driver extra)."),
        param=L("GPU power limit (80 W base, up to 120 W) and HP's CPU/fan table", "Limite de potência da GPU (80 W base, até 120 W) e a tabela de CPU/ventoinha da HP"),
        why=L("You uninstalled OMEN Gaming Hub, so nothing sets Performance at logon: the laptop runs HP's Default table and the RTX stays at the 80 W base. Same calls OMEN Hub makes, from a hard-coded list.",
              "Você desinstalou o OMEN Gaming Hub, então nada liga o modo Desempenho ao entrar: o notebook roda a tabela Padrão da HP e a RTX fica no básico de 80 W. São as mesmas chamadas que o OMEN Hub faz, de uma lista fixa."),
        ops=[{"kind": "hp_perf", "op": {}, "target": {"thermal": "performance", "ctgp": 1, "ppab": 1}, "accept": []}],
        evidence=cat_ev("community", _S_HPWMI, _S_HPFORUM),
        expected=cat_exp("avg_fps", 0, 10, "%", "estimate",
                         L("HP lists this RTX 4060 at 120 W; without OMEN Hub it runs at 80 W. Gain shows in GPU-heavy games. Measure with a game capture.",
                           "A HP anuncia esta RTX 4060 com 120 W; sem o OMEN Hub ela roda a 80 W. O ganho aparece em jogos pesados na GPU. Meça com uma captura de jogo.")),
        measurable="needs_game_capture",
        risk=cat_risk("low", L("More heat and fan noise, within HP's design. Not yet tested on your PC. It may reset after sleep, unplugging or a restart; VOLT re-checks and offers to re-apply.",
                               "Mais calor e ventoinha, dentro do projeto da HP. Ainda não testado no seu PC. Pode voltar ao padrão depois de suspender, tirar da tomada ou reiniciar; o VOLT confere e oferece reaplicar.")),
        needs=cat_needs(admin=True, ac_power=True), profiles=[],
        applicable=lambda c: (bool((c.get("hp") or {}).get("present")), L("HP BIOS interface not found on this PC.", "Interface de BIOS da HP não encontrada neste PC."))))
    S.append(cat_spec(
        id="hp_fan_max", area="laptop", verdict="OFFER", impact=2, experimental=True,
        title=L("HP fans at maximum (experimental)", "Ventoinhas da HP no máximo (experimental)"),
        what=L("Turns on HP's 'max fan' mode through the same BIOS interface. Undo puts the fans back on automatic.",
               "Liga o modo 'ventoinha máxima' da HP pela mesma interface de BIOS. Desfazer volta as ventoinhas para o automático."),
        param=L("Temperatures and thermal limits under long load", "Temperaturas e limites térmicos sob carga longa"),
        why=L("Lower temperatures mean fewer thermal limits in long sessions. Loud.", "Temperaturas menores significam menos limites térmicos em sessões longas. Barulhento."),
        ops=[{"kind": "hp_fanmax", "op": {}, "target": True, "accept": []}],
        evidence=cat_ev("community", _S_HPWMI),
        expected=cat_exp("temps_c", None, None, "C", "estimate", L("A few degrees cooler under load; measure with Stress.", "Alguns graus a menos sob carga; meça no Stress.")),
        measurable="in_session", risk=cat_risk("low", L("Loud. Not yet tested on your PC.", "Barulhento. Ainda não testado no seu PC.")),
        needs=cat_needs(admin=True), profiles=[],
        applicable=lambda c: (bool((c.get("hp") or {}).get("present")), L("HP BIOS interface not found on this PC.", "Interface de BIOS da HP não encontrada neste PC."))))

    # ---------------- NO (listed with the reason, never applied) ----------------
    def no(iid, area, title, reason, *sources):
        S.append(cat_spec(id=iid, area=area, verdict="NO", title=title, no_reason=reason, why=reason,
                          what=L("VOLT lists this so you know why it is not applied.", "O VOLT lista isto para você saber por que não aplica."),
                          evidence=cat_ev("placebo", *sources), measurable="not_performance",
                          expected=cat_exp(None, 0, 0, "%", "literature", reason)))
    no("no_ultimate_plan", "power", L("Ultimate / High performance power plan", "Plano Desempenho máximo / Alto desempenho"),
       L("On laptops it removes the Windows power mode slider (Best performance) and the manufacturer's settings tied to it, and it can lower sustained CPU clocks. Modern Standby laptops only allow Balanced-based plans.",
         "Em notebooks ele remove o seletor de modo de energia (Melhor desempenho) e os ajustes do fabricante ligados a ele, e pode baixar o clock sustentado da CPU. Notebooks com Modern Standby só aceitam planos baseados no Equilibrado."),
       _S_SLIDER, _S_MODERNSTANDBY)
    no("no_mmcss", "system", L("SystemResponsiveness / NetworkThrottlingIndex", "SystemResponsiveness / NetworkThrottlingIndex"),
       L("Values below 10 are clamped to 20 (the default), so the classic 0 does nothing; turning network throttling off raised network driver latency in tests.",
         "Valores abaixo de 10 viram 20 (o padrão), então o famoso 0 não faz nada; desligar o throttling de rede aumentou a latência do driver de rede em testes."),
       _S_MMCSS, _S_NETTHROTTLE)
    no("no_nagle", "network", L("Nagle / TcpAckFrequency / TCPNoDelay", "Nagle / TcpAckFrequency / TCPNoDelay"),
       L("TCP only. CS2, Deadlock and Rocket League send gameplay over UDP, so the effect is zero. Microsoft advises against changing TcpAckFrequency.",
         "Só vale para TCP. CS2, Deadlock e Rocket League mandam o jogo por UDP, então o efeito é zero. A Microsoft recomenda não mudar o TcpAckFrequency."))
    no("no_netsh_tcp", "network", L("netsh TCP autotuning / heuristics / ECN", "netsh autotuning / heuristics / ECN do TCP"),
       L("Already at the defaults that make sense, and TCP only. Games use UDP.", "Já estão nos padrões que fazem sentido, e são só de TCP. Jogos usam UDP."))
    no("no_usb_suspend", "power", L("USB selective suspend off", "Suspensão seletiva de USB desligada"),
       L("Microsoft strongly recommends keeping it; a mouse in use never suspends. VOLT 2 also used a wrong setting GUID (correct: 48e6b7a6-50f5-4782-a5d4-53bb8f07e226), so it never applied.",
         "A Microsoft recomenda fortemente manter; um mouse em uso nunca é suspenso. O VOLT 2 ainda usava o GUID errado (o certo é 48e6b7a6-50f5-4782-a5d4-53bb8f07e226), então nunca aplicou."))
    no("no_pcie_aspm", "power", L("PCIe link power management (ASPM) off", "Gerenciamento de energia do link PCIe (ASPM) desligado"),
       L("No measurable game gain (links wake in microseconds and stay awake under load); costs idle power and heat on a laptop.",
         "Sem ganho mensurável em jogos (os links acordam em microssegundos e ficam acordados sob carga); custa energia e calor parado no notebook."))
    no("no_core_parking", "power", L("Core parking off", "Estacionamento de núcleos desligado"),
       L("No gaming measurement supports it, and it adds idle heat that the GPU shares on a laptop.", "Nenhuma medição em jogos apoia, e soma calor parado que a GPU divide no notebook."), _S_PPM)
    no("no_win32prio", "system", L("Win32PrioritySeparation", "Win32PrioritySeparation"),
       L("The popular 0x26 gives the same time slice as the default, and 24H2 changed the table. No reliable gain.",
         "O famoso 0x26 dá a mesma fatia de tempo que o padrão, e o 24H2 mudou a tabela. Sem ganho confiável."))
    no("no_boost_mode", "power", L("Processor boost mode 'Aggressive'", "Modo de boost do processador 'Agressivo'"),
       L("On Intel CPUs with hardware P-states, 'Enabled' and 'Aggressive' behave the same.", "Em CPUs Intel com P-states por hardware, 'Habilitado' e 'Agressivo' se comportam igual."))
    no("no_bcd_timers", "system", L("bcdedit useplatformclock / disabledynamictick / useplatformtick / tscsyncpolicy", "bcdedit useplatformclock / disabledynamictick / useplatformtick / tscsyncpolicy"),
       L("Microsoft: debugging only. Forcing HPET makes every timing call slower. If found, VOLT offers to remove them.",
         "Microsoft: só para depuração. Forçar o HPET deixa toda chamada de tempo mais lenta. Se encontrar, o VOLT oferece remover."), _S_BCD, _S_QPC)
    no("no_spectre", "security", L("Spectre / Meltdown mitigations off", "Proteções Spectre / Meltdown desligadas"),
       L("Single digit gains at best on modern CPUs, a real security hole, and FACEIT needs the mitigations.",
         "Ganho de poucos por cento no máximo em CPUs modernas, um buraco de segurança real, e o FACEIT exige as proteções."), _S_SPECTRE)
    no("no_sysmain", "services", L("SysMain (Superfetch) off", "SysMain (Superfetch) desligado"),
       L("With 40 GB of RAM and an NVMe SSD there is nothing to gain, and app launches can get slower. Microsoft says do not disable.",
         "Com 40 GB de RAM e SSD NVMe não há o que ganhar, e os apps podem abrir mais devagar. A Microsoft diz para não desativar."), _S_IOT_SVC)
    no("no_standby_cleaner", "system", L("Standby list cleaners (ISLC and similar)", "Limpadores da lista de espera (ISLC e parecidos)"),
       L("You have about 18 GB free of 40 GB: no memory pressure. Their timer feature no longer reaches games since Windows 10 2004.",
         "Você tem cerca de 18 GB livres de 40 GB: sem falta de memória. O recurso de timer deles não chega mais aos jogos desde o Windows 10 2004."))
    no("no_vbs_off", "security", L("Virtualization-based security (VBS) off", "Segurança baseada em virtualização (VBS) desligada"),
       L("FACEIT requires VBS on compatible hardware, and WSL2 uses it.", "O FACEIT exige VBS em hardware compatível, e o WSL2 usa."), _S_FACEIT)
    no("no_nvsmi_limits", "gpu", L("nvidia-smi power limit / clock lock on a laptop", "Limite de potência / trava de clock pelo nvidia-smi no notebook"),
       L("Laptop GPUs reject or ignore the power limit, and locking clocks costs boost. HP's Performance mode is the real lever for the 80 to 120 W range.",
         "GPUs de notebook recusam ou ignoram o limite de potência, e travar o clock tira boost. O modo Desempenho da HP é a alavanca real para a faixa de 80 a 120 W."))
    no("no_dscp", "network", L("DSCP / QoS tagging by default", "Marcação DSCP / QoS por padrão"),
       L("Home routers ignore DSCP unless a DSCP-aware queue is set up. Router SQM is what fixes lag under load.",
         "Roteadores domésticos ignoram DSCP sem uma fila configurada para isso. O SQM no roteador é o que resolve lag sob carga."))
    no("no_irq_tweaks", "system", L("Interrupt moderation off, MSI mode tools, interrupt affinity", "Interrupt moderation desligado, ferramentas de modo MSI, afinidade de interrupções"),
       L("Devices already use MSI-X; Microsoft recommends the default interrupt policy; moderation off adds CPU load exactly when a download runs. Measure only.",
         "Os dispositivos já usam MSI-X; a Microsoft recomenda a política padrão; desligar a moderação soma carga de CPU justo quando há download. Só medir."))
    no("no_kernel_redlines", "security", L("Test signing, debug boot, hypervisor off, DEP/CFG/mitigations off, driver blocklist off", "Assinatura de teste, boot de depuração, hipervisor desligado, DEP/CFG/proteções desligadas, lista de bloqueio de drivers desligada"),
       L("Anti-cheats (FACEIT, Vanguard, BattlEye, EAC) refuse to run or flag the PC, and they open the kernel to attacks. VOLT never touches them.",
         "Os anti-cheats (FACEIT, Vanguard, BattlEye, EAC) se recusam a rodar ou marcam o PC, e abrem o kernel para ataques. O VOLT nunca mexe nisso."), _S_FACEIT, _S_VANGUARD)
    no("no_kernel_tools", "laptop", L("Tools with WinRing0 / RTCore / PawnIO drivers (OmenMon, old Afterburner, some monitors)", "Ferramentas com drivers WinRing0 / RTCore / PawnIO (OmenMon, Afterburner antigo, alguns monitores)"),
       L("These drivers are on FACEIT's forbidden list and conflict with Memory integrity. OmenMon is also unmaintained since Feb 2024. VOLT's HP Performance mode uses no extra driver.",
         "Esses drivers estão na lista proibida do FACEIT e conflitam com a Integridade de memória. O OmenMon também está sem manutenção desde fev/2024. O modo Desempenho da HP do VOLT não usa driver extra."), _S_FACEIT)
    no("no_undervolt", "laptop", L("CPU undervolt", "Undervolt da CPU"),
       L("Locked on this platform, and the tools that try it conflict with Memory integrity and FACEIT. Information only.",
         "Bloqueado nesta plataforma, e as ferramentas que tentam conflitam com a Integridade de memória e o FACEIT. Só informação."))
    S.append(cat_spec(
        id="no_hvci_anticheat", area="security", verdict="NO", hidden_unless="ac_needs_vbs",
        title=L("Memory integrity stays on", "Integridade de memória continua ligada"),
        no_reason=L("Kept on: %s requires it." % (ctx.get("ac_needs_names") or "FACEIT"), "Mantida ligada: %s exige." % (ctx.get("ac_needs_names") or "FACEIT")),
        why=L("Turning it off would block your matches.", "Desligar bloquearia suas partidas."),
        what=L("VOLT will not offer to turn it off while an anti-cheat that needs it is installed or declared.",
               "O VOLT não oferece desligar enquanto um anti-cheat que precisa dela estiver instalado ou declarado."),
        evidence=cat_ev("documented", _S_FACEIT, _S_VANGUARD), measurable="not_performance",
        expected=cat_exp(None, 0, 0, "%", "literature", L("Kept on by design.", "Mantida ligada de propósito."))))

    # ---------------- GUIDES ----------------
    def guide(iid, area, title, why, steps, links, verify, impact=3, applicable=None, expected=None, page=None, extra=None):
        S.append(cat_spec(id=iid, area=area, verdict="GUIDE", impact=impact, title=title, why=why,
                          what=L("Manual step. VOLT explains it and checks the result afterwards.", "Passo manual. O VOLT explica e confere o resultado depois."),
                          guide={"steps": steps, "links": [{"title": t, "url": u} for t, u in links], "verify": verify, "page": page},
                          evidence=cat_ev("documented", *links[:2]) if links else cat_ev("weak"),
                          expected=expected or cat_exp(None, None, None, "", "estimate", L("")), measurable="needs_game_capture",
                          applicable=applicable, extra=extra or {}))
    ext = [d for d in hz_hi if not d.get("internal") and str(d.get("adapter_vendor") or d.get("adapter", "")).lower().find("intel") >= 0]
    mon = ext[0] if ext else None
    mon_hz = safe_int((mon or {}).get("max_hz")) or 200
    guide("guide_display_cable", "displays",
          L("Plug the gaming monitor into HDMI (it is on the Intel port now)", "Ligue o monitor de jogo no HDMI (hoje ele está na porta da Intel)"),
          L("Your %d Hz monitor is on the USB-C port, which is wired to the Intel iGPU, so every frame the RTX 4060 renders is copied across GPUs. The laptop's HDMI port is wired to the RTX (your 60 Hz screen proves it). Free, reversible, no restart; it also enables G-SYNC." % mon_hz,
            "Seu monitor de %d Hz está na porta USB-C, que é ligada na GPU Intel, então todo quadro que a RTX 4060 desenha é copiado entre GPUs. A porta HDMI do notebook é ligada na RTX (sua tela de 60 Hz prova isso). Grátis, reversível, sem reiniciar; também libera o G-SYNC." % mon_hz),
          [L("Unplug the %d Hz monitor from the USB-C port." % mon_hz, "Tire o monitor de %d Hz da porta USB-C." % mon_hz),
           L("Plug it into the laptop's HDMI port with a cable that supports 1080p at %d Hz (HDMI 2.0 or newer). Check that the monitor's HDMI input accepts %d Hz; some cap HDMI lower." % (mon_hz, mon_hz),
             "Ligue na porta HDMI do notebook com um cabo que aguente 1080p a %d Hz (HDMI 2.0 ou mais novo). Confira se a entrada HDMI do monitor aceita %d Hz; alguns limitam o HDMI." % (mon_hz, mon_hz)),
           L("Windows Settings > System > Display > Advanced display: pick %d Hz." % mon_hz, "Configurações do Windows > Sistema > Tela > Configurações avançadas de vídeo: escolha %d Hz." % mon_hz),
           L("Run a VOLT scan again.", "Rode uma verificação do VOLT de novo.")],
          [_S_CROSSGPU], L("VOLT checks that the monitor now shows on the NVIDIA adapter with output HDMI at %d Hz." % mon_hz,
                           "O VOLT confere se o monitor aparece no adaptador da NVIDIA, saída HDMI, a %d Hz." % mon_hz),
          impact=9, applicable=lambda c, _m=mon: (_m is not None, L("No high refresh external monitor on the Intel adapter.", "Nenhum monitor externo de alta taxa no adaptador da Intel.")),
          expected=cat_exp("pc_latency_ms", 0, round(1000.0 / mon_hz, 1), "ms", "estimate",
                           L("Up to about one refresh of latency (%.1f ms at %d Hz) when the copy forces composition. Estimate until measured." % (1000.0 / mon_hz, mon_hz),
                             "Até cerca de um quadro de latência (%s ms a %d Hz) quando a cópia força composição. Estimativa até medir." % (("%.1f" % (1000.0 / mon_hz)).replace(".", ","), mon_hz))),
          extra={"display": (mon or {}).get("device")})
    internal_igpu = [d for d in ctx.get("displays") or [] if d.get("internal") and "intel" in str(d.get("adapter_vendor") or d.get("adapter", "")).lower()]
    guide("guide_mux", "displays", L("Discrete GPU mode (MUX) for the internal screen", "Modo GPU dedicada (MUX) para a tela do notebook"),
          L("Only matters for the laptop's own screen, which is wired through the Intel iGPU in hybrid mode. Needs a restart, and the USB-C screen may go dark in discrete mode (that port is on the Intel GPU).",
            "Só importa para a tela do próprio notebook, que passa pela GPU Intel no modo híbrido. Pede reinício, e a tela no USB-C pode apagar no modo dedicado (essa porta é da GPU Intel)."),
          [L("Do the HDMI step first if you play on the external monitor.", "Faça antes o passo do HDMI se você joga no monitor externo."),
           L("Restart and press F10 to open the BIOS setup. Look for a graphics or display mode option ('Discrete'). If your BIOS does not show it, the switch needs HP's software.",
             "Reinicie e aperte F10 para abrir a BIOS. Procure uma opção de modo gráfico ou de vídeo ('Discrete'). Se a sua BIOS não mostrar, a troca precisa do software da HP."),
           L("Save, restart and run a VOLT scan.", "Salve, reinicie e rode uma verificação do VOLT.")],
          [_S_HPDRIVERS], L("VOLT checks that the internal screen now shows on the NVIDIA adapter.", "O VOLT confere se a tela interna aparece no adaptador da NVIDIA."),
          impact=5, applicable=lambda c, _i=internal_igpu: (bool(_i), L("The internal screen is not on the Intel adapter.", "A tela interna não está no adaptador da Intel.")))
    guide("guide_nvidia_driver", "gpu", L("Update the NVIDIA driver", "Atualizar o driver da NVIDIA"),
          L("Driver %s is below NVIDIA's September 2026 security floor (fixed in 616.56+ or 610.60+). Current WHQL: 617.42." % ((ctx.get("gpu_driver") or "592.82")),
            "O driver %s está abaixo do mínimo de segurança da NVIDIA de setembro de 2026 (corrigido no 616.56+ ou 610.60+). WHQL atual: 617.42." % ((ctx.get("gpu_driver") or "592.82"))),
          [L("Open NVIDIA App > Drivers and install the latest Game Ready driver (or download it from nvidia.com).", "Abra o NVIDIA App > Drivers e instale o Game Ready mais novo (ou baixe em nvidia.com)."),
           L("Optional for a clean slate: DDU in Safe Mode, then install. Not needed for a normal update.", "Opcional para começar do zero: DDU no Modo de Segurança, depois instale. Não precisa para uma atualização normal."),
           L("Restart and run a VOLT scan.", "Reinicie e rode uma verificação do VOLT.")],
          [_S_NVDRV, _S_NVAPP, _S_DDU], L("VOLT reads the driver version after the restart.", "O VOLT lê a versão do driver depois de reiniciar."), impact=6)
    guide("guide_nvidia_app", "gpu", L("NVIDIA App baseline", "Configuração base no NVIDIA App"),
          L("The old NVIDIA Control Panel is retired since driver 610.47; game settings live in NVIDIA App now.",
            "O antigo Painel de Controle da NVIDIA foi aposentado desde o driver 610.47; os ajustes de jogos ficam no NVIDIA App."),
          [L("Install NVIDIA App and keep global settings at default.", "Instale o NVIDIA App e deixe os ajustes globais no padrão."),
           L("With the monitor on HDMI, turn on G-SYNC for it.", "Com o monitor no HDMI, ligue o G-SYNC para ele."),
           L("Prefer in-game Reflex over driver low latency mode.", "Prefira o Reflex dentro do jogo ao modo de baixa latência do driver.")],
          [_S_NVAPP], L("VOLT shows G-SYNC/VRR support in the display list after a scan.", "O VOLT mostra o suporte a G-SYNC/VRR na lista de telas depois de uma verificação."), impact=3)
    caps = []
    for d in ctx.get("displays") or []:
        hz = safe_int(d.get("max_hz")) or 0
        if hz >= 100:
            caps.append("%d Hz -> %d" % (hz, int(hz - hz * hz / 3600.0)))
    guide("guide_reflex_cap", "games", L("Reflex on and an FPS cap a bit below the refresh rate", "Reflex ligado e um limite de FPS um pouco abaixo da taxa da tela"),
          L("The render queue is the largest latency knob: Reflex (On, or On + Boost) removes queued frames when the GPU is the limit. With G-SYNC, cap a bit under the refresh rate (%s)." % (", ".join(caps) or "200 Hz -> 188"),
            "A fila de renderização é o maior botão de latência: o Reflex (Ligado, ou Ligado + Boost) tira quadros enfileirados quando a GPU é o limite. Com G-SYNC, limite um pouco abaixo da taxa (%s)." % (", ".join(caps) or "200 Hz -> 188")),
          [L("CS2 / Deadlock: Video > Advanced > NVIDIA Reflex Low Latency: Enabled.", "CS2 / Deadlock: Vídeo > Avançado > NVIDIA Reflex Low Latency: Ativado."),
           L("Set the in-game FPS limit to the value above for your monitor (fps_max in CS2).", "Coloque o limite de FPS do jogo no valor acima para o seu monitor (fps_max no CS2)."),
           L("Measure with VOLT's game capture (PresentMon) before and after.", "Meça com a captura de jogo do VOLT (PresentMon) antes e depois.")],
          [_S_PRESENTMON], L("A PresentMon capture shows PC latency and frame pacing before vs after.", "Uma captura do PresentMon mostra latência do PC e ritmo dos quadros antes e depois."), impact=7,
          expected=cat_exp("pc_latency_ms", None, None, "ms", "estimate", L("Several ms when GPU-bound (NVIDIA's claims; measure on your PC).", "Vários ms quando a GPU é o limite (dados da NVIDIA; meça no seu PC).")))
    guide("guide_bios", "laptop", L("BIOS update (F.26 to F.27)", "Atualização da BIOS (F.26 para F.27)"),
          L("HP published a newer BIOS for this board. BIOS updates often carry power and fan table fixes.", "A HP publicou uma BIOS mais nova para esta placa. Atualizações de BIOS costumam trazer correções de energia e ventoinha."),
          [L("Plug in the charger and close everything.", "Ligue o carregador e feche tudo."),
           L("Download the BIOS for OMEN 16-wd0000 from HP's support page and run it.", "Baixe a BIOS do OMEN 16-wd0000 na página de suporte da HP e execute."),
           L("If BitLocker is on, have the recovery key at hand (account.microsoft.com/devices/recoverykey).", "Se o BitLocker estiver ligado, tenha a chave de recuperação à mão (account.microsoft.com/devices/recoverykey).")],
          [_S_HPDRIVERS], L("VOLT reads the BIOS version after the update.", "O VOLT lê a versão da BIOS depois da atualização."), impact=3)
    guide("guide_secure_boot_2023", "security", L("Secure Boot 2023 certificates", "Certificados de Secure Boot de 2023"),
          L("Microsoft is replacing the 2011 Secure Boot certificates. FACEIT and Vanguard need Secure Boot, so it should stay healthy.",
            "A Microsoft está trocando os certificados de Secure Boot de 2011. FACEIT e Vanguard exigem Secure Boot, então ele precisa ficar em dia."),
          [L("Keep Windows Update current; it installs the 2023 certificates.", "Mantenha o Windows Update em dia; ele instala os certificados de 2023."),
           L("Update the BIOS when HP offers it (the firmware side of the change).", "Atualize a BIOS quando a HP oferecer (o lado do firmware da mudança).")],
          [_S_SECBOOT], L("VOLT reads UEFICA2023Status in the security check.", "O VOLT lê o UEFICA2023Status na verificação de segurança."), impact=2)
    guide("guide_router_sqm", "network", L("Fix lag under load in the router (SQM)", "Resolver lag com a rede carregada no roteador (SQM)"),
          L("Your idle ping is excellent (about 2 ms). The only thing that can add tens of ms is the router queue filling up when someone downloads or uploads (bufferbloat).",
            "Seu ping parado é excelente (cerca de 2 ms). A única coisa que pode somar dezenas de ms é a fila do roteador enchendo quando alguém baixa ou envia algo (bufferbloat)."),
          [L("Run VOLT's network test or the Waveform bufferbloat test.", "Rode o teste de rede do VOLT ou o teste de bufferbloat da Waveform."),
           L("If the grade is C or worse, turn on SQM / Smart Queue / QoS in the router, set to about 90% of your measured speed.", "Se a nota for C ou pior, ligue SQM / Smart Queue / QoS no roteador, em cerca de 90% da velocidade medida.")],
          [_S_WAVEFORM], L("VOLT's loaded latency test grades it again.", "O teste de latência com carga do VOLT dá a nota de novo."), impact=4)
    guide("guide_recycle_bin", "storage", L("Empty the Recycle Bin", "Esvaziar a Lixeira"),
          L("Your scan saw about 42 GB in the Recycle Bin on a disk that is 87.5% full. VOLT never pre-selects it in the cleaner: check it first.",
            "Sua verificação viu cerca de 42 GB na Lixeira num disco 87,5% cheio. O VOLT nunca marca a Lixeira sozinho na limpeza: confira antes."),
          [L("Open the Recycle Bin and restore anything you still want.", "Abra a Lixeira e restaure o que ainda quiser."),
           L("Empty it (or tick it in VOLT's cleaner).", "Esvazie (ou marque na limpeza do VOLT).")],
          [], L("VOLT shows the free space after the next scan.", "O VOLT mostra o espaço livre depois da próxima verificação."), impact=3, page="cleaner")
    guide("guide_wsl_shutdown", "system", L("Shut down WSL before gaming", "Desligar o WSL antes de jogar"),
          L("The WSL2 / VM process (vmmem) held about 0.8 GB of RAM in your scan.", "O processo do WSL2 / VM (vmmem) segurava cerca de 0,8 GB de RAM na sua verificação."),
          [L("Open a terminal and run: wsl --shutdown", "Abra um terminal e rode: wsl --shutdown")],
          [], L("vmmem disappears from the process list.", "O vmmem some da lista de processos."), impact=2)
    guide("guide_av_leftovers", "security", L("Remove antivirus leftovers", "Remover restos de antivírus"),
          L("Two antivirus engines at once cost CPU and disk. Defender alone is enough for most people. Sophos Connect is a VPN client, not an antivirus.",
            "Dois antivírus ao mesmo tempo custam CPU e disco. O Defender sozinho basta para a maioria. O Sophos Connect é cliente de VPN, não antivírus."),
          [L("Settings > Apps: uninstall antivirus products you do not use.", "Configurações > Apps: desinstale antivírus que você não usa."),
           L("Use the vendor's removal tool for leftovers.", "Use a ferramenta de remoção do fabricante para os restos.")],
          [], L("VOLT's security check lists the active antivirus products.", "A verificação de segurança do VOLT lista os antivírus ativos."), impact=2,
          applicable=lambda c: (bool(c.get("av_extra")), L("Only Defender is active.", "Só o Defender está ativo.")))
    guide("guide_mouse_polling", "input", L("Mouse polling rate and Motion Sync (VXE Dragonfly R1)", "Taxa de polling e Motion Sync do mouse (VXE Dragonfly R1)"),
          L("Sub-millisecond, but free: Motion Sync adds a bit more than 0.5 ms; 1000 to 2000 Hz saves about 0.5 ms (2000 Hz needs the 2K dongle).",
            "Abaixo de 1 ms, mas de graça: o Motion Sync soma pouco mais de 0,5 ms; de 1000 para 2000 Hz economiza cerca de 0,5 ms (2000 Hz precisa do receptor 2K)."),
          [L("Open ATK HUB in Chrome or Edge with the mouse connected.", "Abra o ATK HUB no Chrome ou Edge com o mouse conectado."),
           L("Set polling to 1000 Hz (or 2000 Hz with the 2K dongle) and turn Motion Sync off.", "Coloque o polling em 1000 Hz (ou 2000 Hz com o receptor 2K) e desligue o Motion Sync."),
           L("Close the web driver afterwards; nothing needs to run in the background.", "Feche o driver web depois; nada precisa ficar rodando.")],
          [_S_ATK], L("VOLT's mouse test shows the real report rate.", "O teste de mouse do VOLT mostra a taxa real."), impact=2)
    guide("guide_ram_pair", "system", L("RAM: matched pair (information)", "RAM: par igual (informação)"),
          L("Your RAM is 8 GB + 32 GB (flex mode: only part runs in dual channel). Speed 5200 is the CPU maximum, so there is nothing to enable (no XMP issue). A matched pair (2x16 or 2x32 GB) gives full dual channel.",
            "Sua RAM é 8 GB + 32 GB (modo flex: só parte roda em dual channel). A velocidade 5200 é o máximo da CPU, então não há nada a ligar (não é problema de XMP). Um par igual (2x16 ou 2x32 GB) dá dual channel completo."),
          [L("Only if you plan an upgrade: buy two identical DDR5 SODIMM sticks.", "Só se planejar upgrade: compre dois pentes DDR5 SODIMM iguais.")],
          [], L("VOLT reads the sticks after the change.", "O VOLT lê os pentes depois da troca."), impact=1)
    found = [p for p in ctx.get("hp_programs") or []]
    guide("guide_hp_uninstall", "laptop", L("Remove HP extras you do not need", "Remover extras da HP que você não precisa"),
          L("Found: %s. None of them is needed (you are on a cable; these add background work or ads). Keep HP System Event Utility: it runs the Fn keys." % (", ".join(found) or "none"),
            "Encontrados: %s. Nenhum é necessário (você usa cabo; eles somam trabalho em segundo plano ou propaganda). Mantenha o HP System Event Utility: ele cuida das teclas Fn." % (", ".join(found) or "nenhum")),
          [L("Open VOLT > Programs and uninstall the items listed here, one by one (each opens its own uninstaller).",
             "Abra VOLT > Programas e desinstale os itens listados aqui, um por um (cada um abre o próprio desinstalador)."),
           L("myHP and HP PC Hardware Diagnostics can stay installed; just keep them out of startup.", "O myHP e o HP PC Hardware Diagnostics podem ficar instalados; só tire da inicialização.")],
          [_S_HPDRIVERS], L("They disappear from VOLT's program list.", "Eles somem da lista de programas do VOLT."), impact=2, page="programs",
          applicable=lambda c, _f=found: (bool(_f), L("None found.", "Nenhum encontrado.")), extra={"programs": found})
    return S


# ---------------------------------------------------------------------------
# Context (facts the catalog needs), cached briefly and invalidated after every change
# ---------------------------------------------------------------------------

_CAT_DEMO_HW = {"cpu": "13th Gen Intel(R) Core(TM) i7-13620H", "p_cores": 6, "e_cores": 4, "laptop": True,
                "model": "OMEN by HP Gaming Laptop 16-wd0xxx", "board": "HP 8BA9", "hybrid": True,
                "gpus": [{"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "vendor": "nvidia", "driver": "592.82", "discrete": True},
                         {"name": "Intel(R) UHD Graphics", "vendor": "intel", "discrete": False}]}
_CAT_DEMO_AC = [{"id": "battleye", "name": "BattlEye", "kind": "service", "present": True, "needs_vbs": False},
                {"id": "eac", "name": "EasyAntiCheat", "kind": "service", "present": True, "needs_vbs": False}]


def cat_invalidate():
    with _CAT_LOCK:
        _CAT_CTX["t"] = 0.0
        _CAT_CTX["ctx"] = None
    for k in ("startup", "displays", "nic", "hp_probe", "hags", "leftovers"):
        _FIX_CACHE.pop(k, None)


def _cat_try(fn, default):
    try:
        v = fn()
        return default if v is None else v
    except Exception as e:
        if IS_WIN and not DEMO:
            log("catalog fact failed: %s" % e, level="warn")
        return default


def _cat_context(scan=None, fresh=False):
    with _CAT_LOCK:
        if not fresh and scan is None and _CAT_CTX["ctx"] is not None and time.time() - _CAT_CTX["t"] < 20:
            return _CAT_CTX["ctx"]
    demo = DEMO or not IS_WIN
    ctx = {}
    hw = _cat_try(lambda: hw_detect(), None)
    if not isinstance(hw, dict) or not hw:
        hw = copy.deepcopy(_CAT_DEMO_HW) if demo else {}
    ctx["hw"] = hw
    gpus = hw.get("gpus") or []
    disc = [g for g in gpus if g.get("discrete") or str(g.get("vendor", "")).lower() in ("nvidia", "amd") and "uhd" not in str(g.get("name", "")).lower()]
    integ = [g for g in gpus if g not in disc]
    ctx["hybrid_gpu"] = bool(hw.get("hybrid")) or (bool(disc) and bool(integ))
    dn = (disc[0].get("name") if disc else "dedicated GPU") or "dedicated GPU"
    ctx["dgpu_name"] = re.sub(r"(?i)^nvidia\s+geforce\s+|\s+laptop\s+gpu$", "", dn).strip() or dn
    ctx["gpu_driver"] = (disc[0].get("driver") if disc else None)
    ctx["hybrid_cpu"] = bool(safe_int(hw.get("p_cores"), 0)) and bool(safe_int(hw.get("e_cores"), 0))
    ctx["laptop"] = bool(hw.get("laptop", True))
    acs = _cat_try(lambda: detect_anticheat(), None)
    ac_unknown = not isinstance(acs, list) and not demo
    if not isinstance(acs, list):
        acs = copy.deepcopy(_CAT_DEMO_AC) if demo else []
    # Same setting as detect_anticheat (10). Never set yet -> he plays FACEIT (CONTEXT), so gate by default.
    declared = settings_get("anticheat_declared", None)
    if declared is None:
        declared = ["faceit"]
    ctx["anticheats"] = acs
    ctx["anticheats_declared"] = declared
    needs = [a.get("name") or a.get("id") for a in acs if (a.get("present") or a.get("declared")) and a.get("needs_vbs")]
    needs += [{"faceit": "FACEIT", "vanguard": "Riot Vanguard"}.get(str(d).lower(), str(d)) for d in declared
              if str(d).lower() in ("faceit", "vanguard")]
    if ac_unknown:
        # the anti-cheat check failed: unknown counts as present (DECISIONS 0), so HVCI/VBS off stays locked
        needs.append("FACEIT/Vanguard (not verified)")
    names = []
    for n in needs:
        if n and n not in names:
            names.append(n)
    ctx["ac_needs_vbs"] = bool(names)
    ctx["ac_needs_names"] = " / ".join(names)
    src = _cat_try(lambda: power_source(), None) or ({"on_ac": True} if demo else {})
    ctx["on_ac"] = src.get("on_ac")
    scheme = (_cat_try(lambda: power_active_scheme(), None) if not demo else CAT_SCHEME_BALANCED) or ""
    ctx["scheme"] = scheme
    ov_ok, ov = _jr_read("power_overlay", {})
    ctx["balanced_family"] = str(scheme).lower() not in (CAT_SCHEME_HIGH, CAT_SCHEME_ULTIMATE) and (ov_ok and ov is not None)
    ctx["admin_protection"] = journal_admin_protection()
    ctx["games"] = fix_games()
    ctx["startup"] = fix_startup_list()
    ctx["displays"] = fix_displays()
    ctx["vrr"] = any(d.get("vrr") for d in ctx["displays"])
    ctx["onedrive"] = any("onedrive" in str(e.get("name", "")).lower() for e in ctx["startup"]) or \
        any("onedrive" in str(p).lower() for p in (fix_programs() or []))
    hp_names = ("hp connection optimizer", "hp documentation", "hp privacy settings", "hpprivacysettings", "webadvisor", "mcafee webadvisor")
    ctx["hp_programs"] = sorted(set(str(p) for p in (fix_programs() or []) if any(h in str(p).lower() for h in hp_names)))
    svc = {}
    for name in ["DiagTrack", "HpTouchpointAnalyticsService"] + [n for n, s, _a, _b in FIX_SERVICE_HOGS if s]:
        ok, v = _jr_read("service", {"name": name})
        if ok and isinstance(v, dict):
            svc[name] = dict(v)
    ctx["services"] = svc
    lv = {}
    for lid, hive, path, vname, _d, _a, _b in FIX_LEFTOVERS:
        ok, v = _jr_read_reg_full(hive, path, vname)
        if ok:
            lv[lid] = v
    ctx["leftover_values"] = lv
    ctx["bcd_leftovers"] = fix_leftover_bcd()
    hok, hval = _jr_read("hiberfile", {})
    ctx["hibernate"] = hval if hok and isinstance(hval, dict) else {}
    ctx["hags"] = fix_hags_caps()
    ctx["nic"] = fix_nic_info()
    ctx["hp"] = fix_hp_probe()
    avs = (_fix_cached("av", 300, lambda: av_products()) or []) if not demo else []
    ctx["av_extra"] = [a.get("name") for a in avs or [] if a.get("enabled") and not a.get("defender")]
    if scan is None:
        scan = _cat_try(lambda: scan_latest(), None)
    ctx["scan"] = scan if isinstance(scan, dict) else None
    items = {}
    for e in journal_entries():
        if e.get("status") == "applied" and e.get("item"):
            items.setdefault(e["item"], []).append(e)
    ctx["journal_items"] = items
    ctx["measurements"] = read_json(CAT_MEAS_FILE, {}) or {}
    dis = dict(settings_get("dismissed", {}) or {})
    dis.update(settings_get("cat_dismissed", {}) or {})
    ctx["dismissed"] = dis
    with _CAT_LOCK:
        _CAT_CTX["ctx"] = ctx
        _CAT_CTX["t"] = time.time()
    return ctx


def _cat_all_specs(ctx):
    specs = cat_static_specs(ctx) + fix_dynamic_items(ctx)
    seen = set()
    out = []
    for s in specs:
        if s["id"] in seen:
            continue
        seen.add(s["id"])
        out.append(s)
    return out


# ---------------------------------------------------------------------------
# Item view (U1 section 3.5 model + ARCHITECTURE section 5 fields)
# ---------------------------------------------------------------------------

def _cat_gate(spec, ctx):
    """(applicable, why_not L|None, hidden)."""
    if spec.get("hidden_unless") and not ctx.get(spec["hidden_unless"]):
        return False, None, True
    if spec["verdict"] == "NO":
        return False, spec.get("no_reason"), False
    if spec.get("anticheat_gate") and ctx.get("ac_needs_vbs"):
        return False, L("Kept on: %s requires it." % ctx.get("ac_needs_names"), "Mantida ligada: %s exige." % ctx.get("ac_needs_names")), True
    if ctx.get("admin_protection") and any(_jr_is_hkcu(o["kind"], o["op"]) for o in spec.get("ops") or []):
        return False, L("Blocked: Windows Administrator protection is on, so VOLT cannot change your per-user settings safely. Use Windows Settings.",
                        "Bloqueado: a Proteção de administrador do Windows está ligada, então o VOLT não consegue mudar com segurança as configurações do seu usuário. Use as Configurações do Windows."), False
    fn = spec.get("applicable")
    if fn:
        try:
            ok, why = fn(ctx)
        except Exception:
            ok, why = True, None
        if not ok:
            return False, why, False
    if spec["kind"] == "change" and not spec.get("ops"):
        return False, L("Nothing to change on this PC.", "Nada a mudar neste PC."), False
    return True, None, False


def _cat_params(spec, ctx):
    out = []
    ents = ctx.get("journal_items", {}).get(spec["id"], [])
    for o in spec.get("ops") or []:
        kind, op = o["kind"], dict(o["op"])
        if kind == "power_index" and op.get("scheme") in (None, "", "active"):
            op["scheme"] = ctx.get("scheme") or CAT_SCHEME_BALANCED
        key = _jr_key(kind, op)
        ok, cur = _jr_read(kind, op)
        orig_ent = None
        for e in ents:
            eop = e.get("op") or {}
            try:
                if _jr_key(e["kind"], eop) == key:
                    orig_ent = e
                    break
            except Exception:
                continue
        target = o["target"]
        at = ok and (_jr_eq(kind, cur, target) or any(_jr_eq(kind, cur, a) for a in o.get("accept") or []))
        original = orig_ent.get("before") if orig_ent else (cur if ok else None)
        out.append({"where": journal_target_text(kind, op), "kind": kind, "name": op.get("name") or op.get("pair") or op.get("keyword") or kind,
                    "type": op.get("rtype"), "original": original, "current": cur if ok else None, "target": target,
                    "original_text": journal_fmt_value(kind, op, original) if (orig_ent or ok) else L("unreadable", "ilegível"),
                    "current_text": journal_fmt_value(kind, op, cur) if ok else L("unreadable", "ilegível"),
                    "target_text": journal_fmt_value(kind, op, target), "readable": bool(ok), "at_target": bool(at),
                    "by_volt": bool(orig_ent), "kept": bool(orig_ent and orig_ent.get("kept"))})
    return out


def _cat_state(spec, ctx, params, applicable):
    if spec["verdict"] == "GUIDE":
        return "guide"
    if spec["verdict"] == "NO" or not applicable:
        return "na"
    if not params:
        return "unknown"
    if any(not p["readable"] for p in params):
        return "unknown"
    ents = ctx.get("journal_items", {}).get(spec["id"], [])
    at = [p["at_target"] for p in params]
    st = "original"
    if all(at):
        if ents:
            st = "pending_reboot" if any(journal_entry_pending_reboot(e) for e in ents) else "applied"
        else:
            st = "at_target"
    elif ents:
        st = "partial" if any(at) else "drifted"
    elif any(at):
        st = "partial"
    hook = spec.get("state_hook")
    if hook == "hags":
        caps = ctx.get("hags") or {}
        if caps.get("ok"):
            if caps.get("enabled") and st in ("original", "partial"):
                st = "at_target"
            elif not caps.get("enabled") and st == "applied":
                st = "drifted"
    return st


_CAT_SIMPLE = {"applied": "on", "at_target": "on", "pending_reboot": "on", "original": "off", "drifted": "off",
               "partial": "partial", "unknown": "unknown", "na": "na", "guide": "na"}


def _cat_num(v, lang):
    if v is None:
        return "?"
    s = ("%.1f" % v) if abs(v - round(v)) > 1e-9 else ("%d" % round(v))
    return s.replace(".", ",") if lang == "pt" else s


def _cat_gain_text(spec, measured, params, state):
    exp = spec.get("expected") or {}
    mname = CAT_METRIC_NAMES.get(exp.get("metric") or (measured or {}).get("metric"), ("", ""))
    if measured and measured.get("verdict"):
        v = measured.get("verdict")
        d = safe_float(measured.get("delta_pct"))
        noise = safe_float(measured.get("noise_pct"))
        n = measured.get("n") or ((measured.get("runs_on") or 0) + (measured.get("runs_off") or 0)) or None
        if v in ("gain", "loss") and d is not None:
            sign = "+" if d >= 0 else ""
            return {"kind": "measured", "verdict": v,
                    "text": L("%s%s%% %s (measured on your PC%s%s)" % (sign, _cat_num(d, "en"), mname[0], ", noise %s%%" % _cat_num(noise, "en") if noise is not None else "", ", n=%s" % n if n else ""),
                              "%s%s%% %s (medido no seu PC%s%s)" % (sign, _cat_num(d, "pt"), mname[1], ", ruído %s%%" % _cat_num(noise, "pt") if noise is not None else "", ", n=%s" % n if n else ""))}
        if v == "no_effect":
            return {"kind": "measured", "verdict": v,
                    "text": L("about 0 (within noise %s%%), measured on your PC" % _cat_num(noise, "en"),
                              "cerca de 0 (dentro do ruído de %s%%), medido no seu PC" % _cat_num(noise, "pt"))}
        return {"kind": "measured", "verdict": "inconclusive",
                "text": L("inconclusive measurement on your PC", "medição inconclusiva no seu PC")}
    basis = exp.get("basis")
    if basis == "exact":
        note = exp.get("note") or L("")
        if spec.get("family") == "game_gpu_pref" and params:
            if params[0]["at_target"]:
                return {"kind": "exact", "text": L("already runs on the RTX", "já roda na RTX")}
            return {"kind": "exact", "text": L("will always open on the RTX (today Windows decides)",
                                               "passa a abrir sempre na RTX (hoje o Windows decide)")}
        return {"kind": "exact", "text": note}
    lo, hi, unit = exp.get("low"), exp.get("high"), exp.get("unit") or ""
    if spec["verdict"] in ("NO",):
        return {"kind": "none", "text": L("not applied", "não aplicado")}
    meas = spec.get("measurable")
    if lo is None and hi is None:
        txt = {"needs_game_capture": L("needs a game capture to measure", "precisa de captura de jogo para medir"),
               "needs_reboot": L("not measurable without a restart", "não mensurável sem reiniciar"),
               "not_performance": L("not a performance change", "não é mudança de desempenho")}.get(meas, L("no published number (estimate)", "sem número publicado (estimativa)"))
        return {"kind": "estimate", "text": txt}
    if hi is None:
        return {"kind": "estimate", "text": L("%s: no published number (estimate)" % mname[0], "%s: sem número publicado (estimativa)" % mname[1])}
    return {"kind": "estimate", "text": L("%s to %s %s %s (estimate)" % (_cat_num(lo, "en"), _cat_num(hi, "en"), unit, mname[0]),
                                          "%s a %s %s %s (estimativa)" % (_cat_num(lo, "pt"), _cat_num(hi, "pt"), unit, mname[1]))}


def _cat_measured_block(spec, ctx):
    m = (ctx.get("measurements") or {}).get(spec["id"])
    if not m:
        return None
    return {"metric": m.get("metric") or (spec.get("expected") or {}).get("metric"), "delta_pct": m.get("delta_pct"),
            "noise_pct": m.get("noise_pct"), "ci_low": m.get("ci_low"), "ci_high": m.get("ci_high"),
            "runs_on": m.get("runs_on"), "runs_off": m.get("runs_off"), "n": m.get("n"), "verdict": m.get("verdict"),
            "when": m.get("when"), "method": m.get("method"), "conditions": m.get("conditions")}


def _cat_view(spec, ctx):
    applicable, why_not, hidden = _cat_gate(spec, ctx)
    params = _cat_params(spec, ctx) if spec["kind"] == "change" and applicable else []
    if spec["kind"] == "change" and not applicable and spec.get("ops") and not hidden:
        try:
            params = _cat_params(spec, ctx)
        except Exception:
            params = []
    state = _cat_state(spec, ctx, params, applicable)
    measured = _cat_measured_block(spec, ctx)
    mv = (measured or {}).get("verdict")
    ents = ctx.get("journal_items", {}).get(spec["id"], [])
    needs = dict(spec["needs"])
    if any(_jr_needs_admin(o["kind"], o["op"]) for o in spec.get("ops") or []):
        needs["admin"] = True
    recommended = bool(spec["verdict"] == "AUTO" and applicable and not hidden and mv not in ("loss", "no_effect"))
    dismissed = (ctx.get("dismissed") or {}).get(spec["id"])
    gain = _cat_gain_text(spec, measured, params, state)
    area = CAT_AREA_KEYS.get(spec["area"], spec["area"])
    cur_t = tgt_t = None
    if params:
        if len(params) == 1:
            cur_t, tgt_t = params[0]["current_text"], params[0]["target_text"]
        else:
            n_at = len([p for p in params if p["at_target"]])
            cur_t = L("%d of %d values at target" % (n_at, len(params)), "%d de %d valores no alvo" % (n_at, len(params)))
            tgt_t = L("all %d values" % len(params), "todos os %d valores" % len(params))
    g = spec.get("guide") or {}
    v = {"id": spec["id"], "cat": area, "area": area, "area_en": spec["area"], "kind": spec["kind"], "verdict": spec["verdict"],
         "family": spec.get("family"), "dynamic": bool(spec.get("dynamic")), "name": spec["title"], "title": spec["title"],
         "what": spec["what"], "param": spec["param"], "why": spec["why"], "params": params,
         "evidence": spec["evidence"], "expected": spec["expected"], "measured": measured, "measurable": spec["measurable"],
         "risk": spec["risk"], "risk_level": spec["risk"]["level"], "needs": needs, "reboot": needs["reboot"],
         "admin": needs["admin"], "conflicts": spec.get("conflicts") or [], "anticheat": spec.get("anticheat"),
         "applicable": bool(applicable), "why_not": why_not, "hidden": bool(hidden), "state": state,
         "state_simple": _CAT_SIMPLE.get(state, "unknown"), "auto_safe": bool(spec.get("auto_safe")),
         "recommended": recommended, "rank": None, "profiles": spec.get("profiles") or [], "dismissed": dismissed,
         "no_reason": spec.get("no_reason"), "guide": spec.get("guide"), "temporary": bool(spec.get("temporary")),
         "experimental": bool(spec.get("experimental")), "gain": gain, "gain_text": gain.get("text"),
         "worse_here": mv == "loss", "volt_entries": len(ents), "kept": any(e.get("kept") for e in ents),
         "todo": bool(recommended and state in ("original", "drifted", "partial")),
         "undo": "volt_backup" if spec["kind"] == "change" else None, "extra": spec.get("extra") or {},
         "current_text": cur_t, "target_text": tgt_t, "exact": gain.get("text") if gain.get("kind") == "exact" else None,
         "steps": g.get("steps") or [], "links": g.get("links") or [], "verify": g.get("verify"), "page": g.get("page"),
         "legacy": any(e.get("kept") for e in ents),
         "_score": spec.get("impact", 1) * CAT_CONF.get(spec["evidence"]["level"], 0.5) + (3 if mv == "gain" else 0) - (5 if mv in ("loss", "no_effect") else 0)}
    return v


def cat_items(scan=None, include_hidden=False):
    """Every catalog item with its live state (U1 model). Hidden items (anti-cheat gated) only with include_hidden."""
    ctx = _cat_context(scan)
    out = []
    for s in _cat_all_specs(ctx):
        try:
            v = _cat_view(s, ctx)
        except Exception:
            log_exc("catalog view %s" % s.get("id"))
            continue
        if v["hidden"] and not include_hidden:
            continue
        out.append(v)
    ranked = sorted([v for v in out if v["verdict"] in ("AUTO", "OFFER") and v["applicable"]],
                    key=lambda v: (CAT_VERDICT_ORDER[v["verdict"]], -v["_score"]))
    for i, v in enumerate(ranked):
        v["rank"] = i + 1
    for v in out:
        v.pop("_score", None)
    out.sort(key=lambda v: (CAT_VERDICT_ORDER.get(v["verdict"], 9), v["rank"] or 9999, v["id"]))
    return out


def cat_get(item_id):
    for v in cat_items(include_hidden=True):
        if v["id"] == item_id:
            return v
    return None


def cat_state(item_id):
    v = cat_get(item_id)
    return v["state"] if v else None


def cat_export():
    """Compact state list for the report bundle."""
    return [{"id": v["id"], "verdict": v["verdict"], "state": v["state"], "applicable": v["applicable"],
             "why_not": v["why_not"], "measured": v["measured"], "gain": v["gain_text"], "volt_entries": v["volt_entries"]}
            for v in cat_items(include_hidden=True)]


def cat_summary():
    items = cat_items()
    c = collections.Counter(v["state"] for v in items)
    return {"total": len(items), "by_state": dict(c),
            "todo": [v["id"] for v in items if v["todo"]],
            "worse_here": [v["id"] for v in items if v["worse_here"]],
            "drifted": [v["id"] for v in items if v["state"] == "drifted"]}


# ---------------------------------------------------------------------------
# Apply / revert (job functions)
# ---------------------------------------------------------------------------

def _cat_spec_system(spec):
    return any(_jr_needs_admin(o["kind"], o["op"]) for o in spec.get("ops") or []) and not spec.get("temporary")


def _cat_refuse(iid, msg):
    return {"id": iid, "ok": False, "status": "refused", "message": msg, "ops": []}


def _cat_apply_spec(spec, group, ctx):
    results = []
    reboot = spec["needs"].get("reboot")
    for o in spec["ops"]:
        r = journal_apply_op(o["kind"], o["op"], o["target"], source="catalog:%s" % spec["id"],
                             label_l=spec["title"], group=group, item=spec["id"], reboot=reboot,
                             temporary=spec.get("temporary"), accept=o.get("accept"))
        results.append(r)
        if r["status"] in ("failed", "refused"):
            # roll back the item's earlier ops, plus the failing op itself when it was left in doubt (still active)
            done = [x["entry"] for x in results if x.get("entry") and (x["status"] == "applied" or x.get("in_doubt"))]
            rb = journal_revert_ids(done, force=True) if done else []
            return {"id": spec["id"], "ok": False, "status": "failed", "title": spec["title"],
                    "message": r["message"], "rolled_back": len(rb), "ops": results}
    if all(r["status"] == "already" for r in results):
        return {"id": spec["id"], "ok": True, "status": "already", "title": spec["title"], "ops": results,
                "message": L("Already as recommended; nothing changed.", "Já estava como recomendado; nada mudou.")}
    msg = L("Applied and read back.", "Aplicado e conferido.")
    if reboot:
        msg = L("Applied. Takes effect after a restart.", "Aplicado. Vale depois de reiniciar.")
    elif spec["needs"].get("relogin"):
        msg = L("Applied. Sign out and back in to see all of it.", "Aplicado. Saia e entre na conta para ver tudo.")
    elif (spec.get("extra") or {}).get("restart_game"):
        msg = L("Applied. Takes effect the next time the game starts.", "Aplicado. Vale na próxima vez que o jogo abrir.")
    return {"id": spec["id"], "ok": True, "status": "applied", "title": spec["title"], "ops": results,
            "message": msg, "reboot": bool(reboot)}


def cat_apply(job, ids, force=False, restore_point=None):
    """Job function: apply catalog items by id. Per-item results; a failing item is rolled back alone."""
    if not isinstance(ids, (list, tuple)):
        raise ApiError(400, L("ids must be a list", "ids precisa ser uma lista"))
    job_progress(job, 2, L("Reading the current state", "Lendo o estado atual"))
    ctx = _cat_context(fresh=True)
    specs = {s["id"]: s for s in _cat_all_specs(ctx)}
    results, plan, planned = [], [], set()
    for iid in ids:
        s = specs.get(iid)
        if s is None:
            results.append(_cat_refuse(iid, L("Unknown item.", "Item desconhecido.")))
            continue
        if s["verdict"] == "NO":
            results.append(_cat_refuse(iid, L("VOLT never applies this: %s" % (s.get("no_reason") or {}).get("en", ""),
                                              "O VOLT nunca aplica isto: %s" % (s.get("no_reason") or {}).get("pt", ""))))
            continue
        if s["verdict"] == "GUIDE" or s["kind"] != "change":
            results.append(_cat_refuse(iid, L("This is a manual guide; follow the steps.", "Isto é um guia manual; siga os passos.")))
            continue
        ok, why, hidden = _cat_gate(s, ctx)
        if not ok:
            results.append(_cat_refuse(iid, why or L("Not applicable on this PC.", "Não se aplica a este PC.")))
            continue
        clash = [c for c in s.get("conflicts") or [] if c in planned]
        if clash:
            results.append(_cat_refuse(iid, L("Conflicts with %s in the same batch." % ", ".join(clash),
                                              "Conflita com %s no mesmo lote." % ", ".join(clash))))
            continue
        try:
            st_now = _cat_view(s, ctx)["state"]
        except Exception:
            st_now = None
        if st_now in ("at_target", "applied", "pending_reboot"):
            results.append({"id": iid, "ok": True, "status": "already", "title": s["title"], "ops": [],
                            "message": L("Already as recommended; nothing changed.", "Já estava como recomendado; nada mudou.")})
            continue
        plan.append(s)
        planned.add(iid)
    rp = None
    want_rp = settings_get("auto_restore_point", True) if restore_point is None else bool(restore_point)
    if plan and want_rp and any(_cat_spec_system(s) for s in plan):
        rp = restore_point_create("VOLT %s before changes" % APP_VERSION, job)
    group = journal_group_new("catalog", L("Applied %d item(s)" % len(plan), "Aplicados %d item(ns)" % len(plan))) if plan else None
    for k, s in enumerate(plan):
        if job_cancelled(job):
            results.append(_cat_refuse(s["id"], L("Cancelled before it started.", "Cancelado antes de começar.")))
            continue
        job_progress(job, 10 + int(85 * k / max(1, len(plan))), L("Applying: %s" % s["title"]["en"], "Aplicando: %s" % s["title"]["pt"]))
        try:
            results.append(_cat_apply_spec(s, group, ctx))
        except Exception as e:
            log_exc("apply %s" % s["id"])
            results.append({"id": s["id"], "ok": False, "status": "failed", "message": L("Error: %s" % e, "Erro: %s" % e), "ops": []})
    _jr_after_change()
    c = collections.Counter(r["status"] for r in results)
    rescue = JOURNAL_RESCUE_CMD if os.path.exists(JOURNAL_RESCUE_CMD) else None
    out = {"results": results, "restore_point": rp, "rescue_cmd": rescue,
           "rescue_note": L("If Windows ever misbehaves, VOLT_RESTAURAR.cmd in the volt_data folder undoes these changes without Python.",
                            "Se o Windows se comportar mal, o VOLT_RESTAURAR.cmd na pasta volt_data desfaz estas mudanças sem precisar do Python."),
           "reboot_needed": any(r.get("reboot") for r in results if r.get("status") == "applied"),
           "summary": L("%d applied, %d already fine, %d refused, %d failed" % (c.get("applied", 0), c.get("already", 0), c.get("refused", 0), c.get("failed", 0)),
                        "%d aplicada(s), %d já estavam certas, %d recusada(s), %d falharam" % (c.get("applied", 0), c.get("already", 0), c.get("refused", 0), c.get("failed", 0)))}
    job_progress(job, 100, out["summary"])
    emit("catalog", {"changed": [r["id"] for r in results if r.get("status") == "applied"]})
    return out


def cat_revert(job, ids, force=False):
    """Job function: restore catalog items to what they were before VOLT. Items VOLT never changed are left alone."""
    if not isinstance(ids, (list, tuple)):
        raise ApiError(400, L("ids must be a list", "ids precisa ser uma lista"))
    ents = journal_entries()
    out = []
    for k, iid in enumerate(ids):
        job_progress(job, 5 + int(90 * k / max(1, len(ids))), L("Restoring %s" % iid, "Restaurando %s" % iid))
        mine = [e["id"] for e in ents if e.get("item") == iid and e.get("status") == "applied"]
        if not mine:
            out.append({"id": iid, "ok": True, "status": "nothing",
                        "message": L("VOLT did not change this, so there is nothing to restore (your or Windows' setting is kept).",
                                     "O VOLT não mudou isto, então não há o que restaurar (a configuração sua ou do Windows é mantida).")})
            continue
        res = journal_revert_ids(mine, force=force)
        kinds = collections.Counter(r.get("result") for r in res)
        if kinds.get("failed"):
            st, ok = "failed", False
        elif kinds.get("changed"):
            st, ok = "changed", False
        else:
            st, ok = "reverted", True
        msgs = [r.get("message") for r in res if r.get("result") in ("failed", "changed")]
        out.append({"id": iid, "ok": ok, "status": st, "entries": res,
                    "message": msgs[0] if msgs else L("Restored to the original value.", "Restaurado para o valor original.")})
    _jr_after_change()
    c = collections.Counter(r["status"] for r in out)
    summary = L("%d restored, %d changed since VOLT (skipped), %d failed, %d untouched" % (c.get("reverted", 0), c.get("changed", 0), c.get("failed", 0), c.get("nothing", 0)),
                "%d restaurado(s), %d mudaram depois do VOLT (pulados), %d falharam, %d sem mudança do VOLT" % (c.get("reverted", 0), c.get("changed", 0), c.get("failed", 0), c.get("nothing", 0)))
    job_progress(job, 100, summary)
    return {"results": out, "summary": summary}


def cat_record_measurement(item_id, result):
    """Store an A/B result on a catalog item (B4 calls it). result: A/B result dict (ARCHITECTURE section 5)."""
    if not isinstance(result, dict):
        return None
    with _CAT_LOCK:
        data = read_json(CAT_MEAS_FILE, {}) or {}
        rec = dict(result)
        rec.setdefault("when", now_iso())
        runs = rec.get("runs") or []
        if runs and "runs_on" not in rec:
            rec["runs_on"] = len([r for r in runs if str(r.get("arm")).upper() in ("B", "ON")])
            rec["runs_off"] = len([r for r in runs if str(r.get("arm")).upper() in ("A", "OFF")])
        data[item_id] = rec
        write_json(CAT_MEAS_FILE, data)
    cat_invalidate()
    emit("catalog", {"measured": item_id})
    return rec


def cat_plan_ids(profile="recommended"):
    """Item ids a profile would apply now (only items that are not already at target)."""
    items = cat_items()
    want = ("original", "drifted", "partial")
    if profile == "competitive":
        return [v["id"] for v in items if v["applicable"] and v["state"] in want and
                (v["verdict"] == "AUTO" or ("competitive" in v["profiles"] and v["risk_level"] in ("none", "low")))
                and not v["experimental"] and not v["temporary"]]
    return [v["id"] for v in items if v["recommended"] and v["state"] in want]


def cat_plan_apply(job, profile="recommended", ids=None, restore_point=None):
    if profile == "original" and ids is None:
        return journal_restore_all(job)
    if ids is None:
        ids = cat_plan_ids(profile)
    clean = []
    for i in ids:
        i = str(i)
        if i.startswith(("guide:", "group:")):
            continue
        for p in ("tweak:", "fix:", "catalog:"):
            if i.startswith(p):
                i = i[len(p):]
        clean.append(i)
    return cat_apply(job, clean, restore_point=restore_point)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@route("GET", "/api/catalog")
def api_catalog(req):
    q = getattr(req, "query", {}) or {}
    items = cat_items(include_hidden=str(q.get("hidden", "0")) == "1")
    ctx = _cat_context()
    return {"items": items, "count": len(items),
            "counts": dict(collections.Counter(v["state"] for v in items)),
            "anticheat": {"needs_vbs": ctx.get("ac_needs_vbs"), "names": ctx.get("ac_needs_names"),
                          "detected": [a.get("name") for a in ctx.get("anticheats") or [] if a.get("present")],
                          "declared": ctx.get("anticheats_declared")},
            "admin_protection": ctx.get("admin_protection"), "on_ac": ctx.get("on_ac"),
            "journal": journal_counts(), "demo": DEMO, "dry": DRY_RUN}


@route("POST", "/api/catalog/apply")
def api_catalog_apply(req):
    body = getattr(req, "body", {}) or {}
    ids = _jr_ids_from(body)
    rp = body.get("restore_point")
    return job_submit("catalog_apply", L("Apply %d change(s)" % len(ids), "Aplicar %d mudança(s)" % len(ids)), cat_apply, ids,
                      restore_point=None if rp is None else bool(rp), exclusive=True)


@route("POST", "/api/catalog/revert")
def api_catalog_revert(req):
    body = getattr(req, "body", {}) or {}
    ids = _jr_ids_from(body)
    return job_submit("catalog_revert", L("Restore %d item(s)" % len(ids), "Restaurar %d item(ns)" % len(ids)), cat_revert, ids,
                      force=bool(body.get("force")), exclusive=True)


@route("POST", "/api/catalog/dismiss")
def api_catalog_dismiss(req):
    body = getattr(req, "body", {}) or {}
    iid = body.get("id")
    if not isinstance(iid, str) or len(iid) > 300:
        raise ApiError(400, L("Expected an id.", "Esperava um id."))
    d = settings_get("cat_dismissed", {}) or {}
    if body.get("reason") is None:
        d.pop(iid, None)
    else:
        d[iid] = {"reason": str(body.get("reason"))[:300], "when": now_iso()}
    settings_set("cat_dismissed", d)
    cat_invalidate()
    return {"ok": True, "dismissed": d.get(iid)}


@route("POST", "/api/plan/apply")
def api_plan_apply(req):
    body = getattr(req, "body", {}) or {}
    profile = str(body.get("profile") or "recommended")[:40]
    ids = _jr_ids_from(body, required=False)
    if ids is None and profile not in ("recommended", "competitive", "original"):
        raise ApiError(400, L("Unknown profile.", "Perfil desconhecido."))
    rp = body.get("restore_point")
    return job_submit("plan_apply", L("Apply the plan (%s)" % profile, "Aplicar o plano (%s)" % profile), cat_plan_apply,
                      profile, ids, restore_point=None if rp is None else bool(rp), exclusive=True)


