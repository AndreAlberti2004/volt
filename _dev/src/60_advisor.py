# ===========================================================================
# MODULE 60_advisor.py
# ===========================================================================
# ---------------------------------------------------------------------------
# 60_advisor: recommended plan (decision first), guided steps, per-game advice and the fps cap calculator.
#   adv_plan(scan, profile) -> [plan items]   (ARCHITECTURE 5: {order, kind, ref, title, why, expected, risk, reboot,
#                                              auto} plus param, basis, effort, steps, verify, links, source)
#   adv_guide(id, scan) / adv_guides(scan) / adv_game_advice(scan) / adv_fps_cap(refresh)
# Order: the scan's top actions (biggest lever first), then AUTO catalog items, then guides, then OFFER items.
# Expected gains are labeled "estimated" (literature) or "measured" (A/B on his PC). Nothing here changes the system.
# ---------------------------------------------------------------------------

ADV_PROFILES = {
    "competitive": L("Competitive (max FPS, lowest latency)", "Competitivo (máximo FPS, menor latência)"),
    "balanced": L("Balanced (performance with sane noise)", "Equilibrado (desempenho com ruído razoável)"),
    "quiet": L("Quiet (less heat and fan noise)", "Silencioso (menos calor e ruído)"),
}
ADV_LINKS = {
    "nvidia_driver": "https://www.nvidia.com/en-us/geforce/drivers/",
    "nvidia_app": "https://www.nvidia.com/en-us/software/nvidia-app/",
    "ddu": "https://www.wagnardsoft.com/display-driver-uninstaller-ddu",
    "hp_drivers": "https://support.hp.com/drivers",
    "secure_boot": "https://learn.microsoft.com/troubleshoot/windows-client/windows-security/update-secure-boot-certificates",
    "faceit": "https://support.faceit.com/hc/en-us/articles/23117181142556",
    "win_release": "https://learn.microsoft.com/en-us/windows/release-health/windows11-release-information",
}
ADV_GAMES = [  # id, name, steam appid, exe names (lower), name regex
    ("cs2", "Counter-Strike 2", "730", ("cs2.exe",), r"counter-strike 2"),
    ("deadlock", "Deadlock", "1422450", ("deadlock.exe",), r"^deadlock$"),
    ("valorant", "VALORANT", None, ("valorant.exe", "valorant-win64-shipping.exe"), r"valorant"),
    ("rocketleague", "Rocket League", "252950", ("rocketleague.exe",), r"rocket league"),
]


def adv_fps_cap(refresh):
    """Reflex-style cap: refresh - refresh^2/3600 (fits NVIDIA's auto caps: 200 Hz -> 188.9, 165 Hz -> 157.4,
    144 -> 138.2, 240 -> 224). 'cap' is rounded down (for fps_max), 'reflex_auto' is what Reflex + V-SYNC picks."""
    r = safe_float(refresh, None)
    if not r or r <= 0:
        return None
    exact = r - r * r / 3600.0
    return {"refresh": int(round(r)), "exact": round(exact, 1), "cap": int(math.floor(exact + 1e-9)),
            "reflex_auto": int(round(exact))}


def _adv_check(scan, cid):
    for c in (scan or {}).get("checks") or []:
        if c.get("id") == cid:
            return c
    return None


def _adv_bad(scan, cid, sevs=("minor", "major", "critical")):
    c = _adv_check(scan, cid)
    return bool(c) and c.get("severity") in sevs


def _adv_routing(scan):
    c = _adv_check(scan, "DSP-1") or {}
    return ((c.get("raw") or {}).get("routing") or {}), c


def _adv_gaming_hz(scan):
    rt, _c = _adv_routing(scan)
    hz = rt.get("gaming_hz")
    if not hz:
        rows = ((scan or {}).get("facts") or {}).get("displays") or []
        hz = max([safe_int(r.get("max_hz") or r.get("hz"), 0) or 0 for r in rows] or [0])
    return hz or 60


def _adv_is_omen(scan):
    hw = (scan or {}).get("hw") or {}
    return bool(re.search(r"(?i)omen|victus|8BA9", "%s %s" % (hw.get("model") or "", hw.get("board") or "")))


def _adv_catalog(scan):
    fn = globals().get("cat_items")
    if not callable(fn):
        return []
    try:
        items = fn(scan)
        return [i for i in (items or []) if isinstance(i, dict) and i.get("id")]
    except Exception as e:
        log("advisor: cat_items failed: %s" % e, level="warn")
        return []


def _adv_hp_ref(cat):
    idx = dict((i["id"], i) for i in cat)
    fn = globals().get("health_hp_perf_ref")
    return fn(idx) if callable(fn) else "hp_perf_mode"


# ---------------------------------------------------------------------------
# Guides. Each builder returns a dict or None when it does not apply to this PC.
# ---------------------------------------------------------------------------

def _adv_g(gid, title, why, steps, verify, expected, basis="estimated", effort=2, reboot=False, risk="none",
           links=None, param=None, experimental=False):
    return {"id": gid, "title": title, "why": why, "steps": steps, "verify": verify, "expected": expected,
            "basis": basis, "effort": effort, "reboot": reboot, "risk": risk, "links": links or [], "param": param,
            "experimental": experimental}


def _adv_guide_display_cable(scan, ctx):
    rt, c = _adv_routing(scan)
    if rt.get("case") not in ("swap_cables", "move_to_hdmi"):
        return None
    hz = rt.get("gaming_hz") or 0
    return _adv_g("display_cable", L("Plug the %d Hz monitor into HDMI (wired to the RTX)" % hz,
                                     "Ligue o monitor de %d Hz no HDMI (ligado à RTX)" % hz),
                  c.get("detail"), c.get("steps") or [], L(
                      "VOLT scans again: the %d Hz screen must show 'NVIDIA GeForce RTX' as its adapter. Then capture the "
                      "same game before and after with PresentMon to measure the real gain." % hz,
                      "O VOLT verifica de novo: a tela de %d Hz tem que aparecer com o adaptador 'NVIDIA GeForce RTX'. "
                      "Depois capture o mesmo jogo antes e depois com o PresentMon para medir o ganho real." % hz),
                  L("Estimated +5 to 15% avg FPS, lower input latency, and G-SYNC becomes possible on that screen (S2, "
                    "reviews of MUX tests). Not measured on your PC yet.",
                    "Estimado +5 a 15% de FPS médio, menor latência, e o G-SYNC passa a ser possível nessa tela (S2, "
                    "reviews de testes de MUX). Ainda não medido no seu PC."), effort=3,
                  param=L("avg FPS and latency on the gaming screen", "FPS médio e latência na tela de jogo"))


def _adv_guide_mux(scan, ctx):
    rt, c = _adv_routing(scan)
    if rt.get("case") not in ("internal_on_igpu", "hdmi_on_igpu") and not ctx.get("all"):
        return None
    return _adv_g("mux_discrete", L("Discrete mode (MUX) for the laptop screen", "Modo Discreto (MUX) para a tela do notebook"),
                  L("Only matters if you game on the laptop's own screen: in Hybrid mode that screen is drawn by the Intel "
                    "chip. Discrete mode wires it to the RTX.",
                    "Só importa se você joga na tela do próprio notebook: no modo Híbrido ela é desenhada pelo chip da "
                    "Intel. O modo Discreto liga ela à RTX."),
                  [L("Save your work and restart. Press F10 repeatedly at power on to open the BIOS.",
                     "Salve o que estiver aberto e reinicie. Aperte F10 várias vezes ao ligar para abrir a BIOS."),
                   L("Under Configuration, look for a Graphics / Display mode option and choose Discrete.",
                     "Em Configuration, procure a opção de modo gráfico e escolha Discrete (Discreto)."),
                   L("Save and exit (F10). Windows starts with the RTX driving the laptop screen.",
                     "Salve e saia (F10). O Windows inicia com a RTX desenhando a tela do notebook."),
                   L("If a screen on the USB-C port goes dark or something misbehaves, set Hybrid again in the same place.",
                     "Se uma tela na USB-C ficar sem imagem ou algo der errado, volte para Hybrid no mesmo lugar.")],
                  L("VOLT scans again: the laptop screen must show the RTX as its adapter.",
                    "O VOLT verifica de novo: a tela do notebook tem que aparecer na RTX."),
                  L("Same gain as the cable fix, for the laptop screen. Costs battery life.",
                    "Mesmo ganho da troca de cabo, para a tela do notebook. Gasta mais bateria."), effort=3, reboot=True,
                  risk="low")


def _adv_guide_hp_perf(scan, ctx):
    if not _adv_is_omen(scan) or ctx.get("profile") == "quiet":
        return None
    if not (_adv_bad(scan, "PWR-4") or _adv_bad(scan, "PWR-5", ("unknown",)) or _adv_bad(scan, "GPU-4") or ctx.get("all")):
        return None
    ref = ctx.get("hp_ref") or "hp_perf_mode"
    have = ref in ctx.get("cat_ids", ())
    c4 = _adv_check(scan, "PWR-4") or {}
    raw = c4.get("raw") or {}
    drop = ""
    if raw.get("early_mhz") and raw.get("late_mhz"):
        drop = " (%.0f > %.0f MHz)" % (raw["early_mhz"], raw["late_mhz"])
    return _adv_g("hp_perf_ab", L("HP Performance mode, measured A/B", "Modo Desempenho da HP, medido A/B"),
                  L("Without OMEN Gaming Hub nothing sets HP's Performance thermal profile, so the CPU falls to its "
                    "long-term power limit under load%s and the GPU stays at its 80 W base. VOLT's own HP Performance mode "
                    "uses HP's BIOS interface (the same calls the Hub made, no extra driver, works with Memory Integrity "
                    "and FACEIT)." % drop,
                    "Sem o OMEN Gaming Hub nada liga o perfil térmico Desempenho da HP, então a CPU cai para o limite de "
                    "potência de longo prazo sob carga%s e a GPU fica nos 80 W de base. O Modo Desempenho da HP do VOLT usa "
                    "a interface de BIOS da HP (as mesmas chamadas do Hub, sem driver extra, funciona com Integridade de "
                    "Memória e FACEIT)." % drop),
                  [L("Plug in the original HP charger (the strong barrel one) and close games.",
                     "Ligue o carregador original da HP (o de plugue redondo) e feche os jogos."),
                   L("Tune Lab: run the sustained CPU test once on the current (Default) profile as the baseline.",
                     "Tune Lab: rode o teste sustentado de CPU uma vez no perfil atual (Padrão) como referência."),
                   L("Apply 'HP Performance mode' (experimental). VOLT reads the BIOS interface first and refuses if this "
                     "laptop does not answer as expected." if have else
                     "Apply 'HP Performance mode' (experimental) from the Tweaks page when your VOLT build has it.",
                     "Aplique o 'Modo Desempenho da HP' (experimental). O VOLT lê a interface da BIOS antes e recusa se o "
                     "notebook não responder como esperado." if have else
                     "Aplique o 'Modo Desempenho da HP' (experimental) na página de Ajustes quando o seu VOLT tiver o item."),
                   L("Run the same test again. VOLT alternates both profiles (ABBA) and shows the gain with its confidence "
                     "interval. Keep it only if the gain is above the test noise.",
                     "Rode o mesmo teste de novo. O VOLT alterna os dois perfis (ABBA) e mostra o ganho com o intervalo de "
                     "confiança. Mantenha só se o ganho ficar acima do ruído do teste."),
                   L("The firmware may forget the mode after a restart, sleep or charger change: re-apply it from VOLT.",
                     "O firmware pode esquecer o modo depois de reiniciar, suspender ou trocar o carregador: reaplique "
                     "pelo VOLT.")],
                  L("Tune Lab result on the item: measured % change of the sustained CPU clock (and GPU watts in a game).",
                    "Resultado do Tune Lab no item: variação medida do clock sustentado da CPU (e watts da GPU em jogo)."),
                  L("Estimated +5 to 15% sustained CPU clock, +3 to 10% avg FPS in CS2, GPU up to 120 W in GPU-bound games "
                    "(R5, S2). More heat and fan noise.",
                    "Estimado +5 a 15% de clock sustentado da CPU, +3 a 10% de FPS médio no CS2, GPU até 120 W em jogos "
                    "pesados de GPU (R5, S2). Mais calor e ruído."), effort=1, risk="low", experimental=True,
                  param=L("sustained CPU clock, GPU power limit", "clock sustentado da CPU, limite de potência da GPU"))


def _adv_guide_nvidia_driver(scan, ctx):
    if not (_adv_bad(scan, "GPU-5") or _adv_bad(scan, "EVT-3") or ctx.get("all")):
        return None
    ref = HEALTH_REF["nvidia"] if "HEALTH_REF" in globals() else {"latest": "617.42", "hotfix": "617.70"}
    c = _adv_check(scan, "GPU-5") or {}
    return _adv_g("nvidia_driver", L("Update the NVIDIA driver to %s (clean install)" % ref["latest"],
                                     "Atualize o driver NVIDIA para %s (instalação limpa)" % ref["latest"]),
                  c.get("detail") or L("The NVIDIA driver needs an update.", "O driver NVIDIA precisa de atualização."),
                  [L("Download %s from nvidia.com (GeForce RTX 40 Series (Notebooks), Windows 11) or from the NVIDIA App > "
                     "Drivers." % ref["latest"], "Baixe o %s em nvidia.com (GeForce RTX 40 Series (Notebooks), Windows 11) "
                     "ou pelo NVIDIA App > Drivers." % ref["latest"]),
                   L("Run it, choose Custom, tick 'Perform a clean installation'.",
                     "Execute, escolha Personalizada e marque 'Executar uma instalação limpa'."),
                   L("After the restart, open Device Manager > Software devices and check that 'NVIDIA Platform Controllers "
                     "and Framework' is there (Dynamic Boost needs it).",
                     "Depois de reiniciar, abra o Gerenciador de Dispositivos > Dispositivos de software e confira se "
                     "'NVIDIA Platform Controllers and Framework' está lá (o Dynamic Boost precisa dele)."),
                   L("The old NVIDIA Control Panel is gone since driver 610.47: settings now live in the NVIDIA App.",
                     "O antigo Painel de Controle NVIDIA não existe mais desde o driver 610.47: as configurações ficam no "
                     "NVIDIA App."),
                   L("Use DDU only if something breaks (safe mode, remove NVIDIA only, never Intel). Skip hotfix %s unless "
                     "you have its specific problem." % ref.get("hotfix", ""),
                     "Use o DDU só se algo quebrar (modo seguro, remova só a NVIDIA, nunca a Intel). Pule o hotfix %s, a "
                     "menos que tenha o problema específico dele." % ref.get("hotfix", ""))],
                  L("VOLT scans again: the driver check must show the new version as patched.",
                    "O VOLT verifica de novo: o item do driver tem que mostrar a versão nova com as correções."),
                  L("Security fixes; FPS changes are small. A clean install also resets per-game NVIDIA settings.",
                    "Correções de segurança; o FPS muda pouco. A instalação limpa também zera as configurações por jogo da "
                    "NVIDIA."), basis="none", effort=2, reboot=True, risk="low",
                  links=[{"label": "NVIDIA drivers", "url": ADV_LINKS["nvidia_driver"]},
                         {"label": "NVIDIA App", "url": ADV_LINKS["nvidia_app"]},
                         {"label": "DDU", "url": ADV_LINKS["ddu"]}])


def _adv_guide_nvidia_app(scan, ctx):
    gpu = ((scan or {}).get("facts") or {}).get("gpu") or {}
    if not ("nvidia" in str(gpu.get("name") or "").lower() or ctx.get("all")):
        return None
    vs_en = "Use the 3D application setting" if not ctx.get("gsync") else "On (with G-SYNC on and Reflex in game)"
    vs_pt = "Usar a configuração do aplicativo 3D" if not ctx.get("gsync") else "Ligado (com G-SYNC ligado e Reflex no jogo)"
    return _adv_g("nvidia_app_baseline", L("NVIDIA App: baseline settings", "NVIDIA App: configuração base"),
                  L("One sane global setup, then per-game Reflex. Most 'secret' NVIDIA tweaks change nothing measurable.",
                    "Uma configuração global sensata e Reflex por jogo. A maioria dos ajustes 'secretos' da NVIDIA não muda "
                    "nada mensurável."),
                  [L("Graphics > Global settings: Low Latency Mode On; Max Frame Rate Off; Background Application Max Frame "
                     "Rate 30 (cooler when you alt-tab).", "Gráficos > Configurações globais: Modo de baixa latência Ligado; "
                     "Taxa de quadros máxima Desligada; Taxa máxima para aplicativos em segundo plano 30 (esfria quando você "
                     "sai do jogo)."),
                   L("Power management mode Normal; Vertical sync: %s." % vs_en,
                     "Modo de gerenciamento de energia Normal; Sincronização vertical: %s." % vs_pt),
                   L("Texture filtering Quality; Shader cache size 10 GB; Threaded optimization Auto; Preferred refresh rate "
                     "Highest available; Smooth Motion Off; DLSS override Latest.",
                     "Filtragem de textura Qualidade; Cache de shader 10 GB; Otimização em threads Automático; Taxa de "
                     "atualização preferida A mais alta disponível; Smooth Motion Desligado; DLSS override Mais recente."),
                   L("NVIDIA App Settings: turn automatic game optimization off (it rewrites your in-game settings).",
                     "Configurações do NVIDIA App: desligue a otimização automática de jogos (ela reescreve suas "
                     "configurações dentro dos jogos).")],
                  L("Nothing to measure here: these are defaults that avoid surprises.",
                    "Nada para medir aqui: são padrões que evitam surpresas."),
                  L("Small; mainly consistency and no hidden caps.", "Pequeno; principalmente consistência e nenhum limite "
                    "escondido."), basis="none", effort=2, links=[{"label": "NVIDIA App", "url": ADV_LINKS["nvidia_app"]}])


def _adv_guide_reflex_cap(scan, ctx):
    hz = _adv_gaming_hz(scan)
    cap = adv_fps_cap(hz) or {}
    quiet = ctx.get("profile") == "quiet"
    qcap = min(cap.get("cap") or 120, 120)
    gs = ctx.get("gsync")
    steps = [L("In games with NVIDIA Reflex (CS2, Valorant, Deadlock if offered): Reflex Enabled. 'Enabled + Boost' only "
               "after a VOLT A/B: on a laptop Boost spends power the CPU could use.",
               "Em jogos com NVIDIA Reflex (CS2, Valorant, Deadlock se tiver): Reflex Ativado. 'Ativado + Boost' só depois "
               "de um A/B no VOLT: no notebook o Boost gasta energia que a CPU poderia usar."),
             L("Cap for your %d Hz screen: %d fps (formula refresh - refresh x refresh / 3600 = %.1f). Use the game's own "
               "limiter first (CS2: fps_max %d); the NVIDIA App limiter is second best." % (hz, cap.get("cap", 0),
                                                                                          cap.get("exact", 0), cap.get("cap", 0)),
               "Limite para a sua tela de %d Hz: %d fps (fórmula taxa - taxa x taxa / 3600 = %.1f). Use primeiro o limitador "
               "do próprio jogo (CS2: fps_max %d); o limitador do NVIDIA App é a segunda opção." % (
                   hz, cap.get("cap", 0), cap.get("exact", 0), cap.get("cap", 0)))]
    if gs:
        steps.append(L("G-SYNC is possible on this screen: G-SYNC on, driver V-SYNC on, in-game V-Sync off. Reflex then "
                       "caps at about %d fps by itself." % cap.get("reflex_auto", 0),
                       "O G-SYNC é possível nesta tela: G-SYNC ligado, V-SYNC do driver ligado, V-Sync do jogo desligado. O "
                       "Reflex então limita em cerca de %d fps sozinho." % cap.get("reflex_auto", 0)))
    else:
        steps.append(L("Today this screen is on the Intel chip, so no G-SYNC: play uncapped with Reflex, or cap at %d if "
                       "you want less heat. After the HDMI swap, turn G-SYNC on and use the cap." % cap.get("cap", 0),
                       "Hoje esta tela está no chip da Intel, então sem G-SYNC: jogue sem limite com Reflex, ou limite em %d "
                       "se quiser menos calor. Depois da troca para o HDMI, ligue o G-SYNC e use o limite." % cap.get("cap", 0)))
    steps.append(L("Games without Reflex (Rocket League, Assetto Corsa, BO2): NVIDIA Low Latency Mode Ultra if you run "
                   "uncapped above the refresh rate; otherwise On + in-game cap.",
                   "Jogos sem Reflex (Rocket League, Assetto Corsa, BO2): Modo de baixa latência Ultra se rodar sem limite "
                   "acima da taxa da tela; senão Ligado + limite no jogo."))
    if quiet:
        steps.append(L("Quiet profile: cap heavy or casual games at %d fps (Civ VI, Lethal Company: 60 to 90)." % qcap,
                       "Perfil silencioso: limite jogos pesados ou casuais em %d fps (Civ VI, Lethal Company: 60 a 90)." % qcap))
    return _adv_g("reflex_cap", L("Reflex and fps cap for %d Hz" % hz, "Reflex e limite de fps para %d Hz" % hz),
                  L("In Reflex games an in-game cap costs almost no latency; without Reflex a driver cap costs 5 to 10 ms "
                    "versus in-game (S3).", "Em jogos com Reflex, o limite dentro do jogo quase não custa latência; sem "
                    "Reflex, o limite do driver custa 5 a 10 ms a mais que o do jogo (S3)."), steps,
                  L("Capture a match with VOLT: frame times should be flat at the cap, with fewer spikes in the 1% low "
                    "(average of the slowest 1% of frames).", "Capture uma partida com o VOLT: os tempos de quadro devem "
                    "ficar retos no limite, com menos picos no 1% low (média do 1% de quadros mais lentos)."),
                  L("Smoother frame pacing and stable latency; less heat with a cap.", "Ritmo de quadros mais estável e "
                    "latência estável; menos calor com limite."), basis="estimated", effort=2,
                  param=L("latency and frame pacing", "latência e ritmo de quadros"))


def _adv_simple(gid, check_ids, title, why, steps, verify, expected, effort=2, reboot=False, links=None, sevs=None,
                basis="none", risk="none"):
    def build(scan, ctx):
        sv = sevs or ("minor", "major", "critical")
        if not ctx.get("all") and not any(_adv_bad(scan, c, sv) for c in check_ids):
            return None
        return _adv_g(gid, title, why, steps, verify, expected, basis=basis, effort=effort, reboot=reboot, links=links,
                      risk=risk)
    return build


ADV_GUIDES = collections.OrderedDict([
    ("display_cable", _adv_guide_display_cable),
    ("mux_discrete", _adv_guide_mux),
    ("hp_perf_ab", _adv_guide_hp_perf),
    ("nvidia_driver", _adv_guide_nvidia_driver),
    ("nvidia_app_baseline", _adv_guide_nvidia_app),
    ("reflex_cap", _adv_guide_reflex_cap),
    ("wsl_shutdown", _adv_simple(
        "wsl_shutdown", ("WIN-9",), L("Stop WSL before gaming", "Pare o WSL antes de jogar"),
        L("A WSL2/Docker virtual machine keeps RAM and wakes CPU cores in the background.",
          "Uma máquina virtual WSL2/Docker segura RAM e acorda núcleos da CPU em segundo plano."),
        [L("Open PowerShell and run: wsl --shutdown", "Abra o PowerShell e rode: wsl --shutdown"),
         L("If Docker Desktop is installed, turn off 'Start Docker Desktop when you sign in'.",
           "Se tiver o Docker Desktop, desligue 'Start Docker Desktop when you sign in'."),
         L("Optional: limit WSL memory in %UserProfile%\\.wslconfig ([wsl2] memory=4GB).",
           "Opcional: limite a memória do WSL em %UserProfile%\\.wslconfig ([wsl2] memory=4GB).")],
        L("VOLT scans again: no vmmem process.", "O VOLT verifica de novo: nenhum processo vmmem."),
        L("Frees RAM; estimated 0 to 3% on 1% lows.", "Libera RAM; estimado 0 a 3% no 1% low."), basis="estimated")),
    ("recycle_bin", _adv_simple(
        "recycle_bin", ("STO-1",), L("Free disk space (Recycle Bin, hibernation file)", "Libere espaço (Lixeira, arquivo "
                                                                                       "de hibernação)"),
        L("The SSD is getting full; the biggest items are already deleted files.",
          "O SSD está enchendo; os maiores itens são arquivos já apagados."),
        [L("Open the Recycle Bin, check nothing there is needed, then Empty Recycle Bin. VOLT never empties it for you.",
           "Abra a Lixeira, confira se nada ali faz falta e clique em Esvaziar Lixeira. O VOLT nunca esvazia por você."),
         L("Optional: VOLT's 'Hibernation file: reduced' keeps Fast Startup and frees about half of hiberfil.sys.",
           "Opcional: o item 'Arquivo de hibernação: reduzido' do VOLT mantém a Inicialização Rápida e libera cerca de "
           "metade do hiberfil.sys."),
         L("Optional: Settings > System > Storage > Storage Sense, empty the bin every 30 days.",
           "Opcional: Configurações > Sistema > Armazenamento > Sensor de Armazenamento, esvaziar a lixeira a cada 30 dias.")],
        L("VOLT scans again: free space above 20%.", "O VOLT verifica de novo: espaço livre acima de 20%."),
        L("Free space; no FPS change.", "Espaço livre; sem mudança de FPS."))),
    ("bios_update", _adv_simple(
        "bios_update", ("FW-1", "GPU-1"), L("Check for a newer HP BIOS", "Veja se há BIOS nova da HP"),
        L("BIOS updates bring fixes (and Secure Boot certificates), not FPS. Some owners reported problems after F.27, so "
          "read the notes first.", "Atualizações de BIOS trazem correções (e certificados do Secure Boot), não FPS. Alguns "
          "donos relataram problemas depois da F.27, então leia as notas antes."),
        [L("Open HP's driver page for your model (HP Support Assistant or support.hp.com/drivers).",
           "Abra a página de drivers da HP do seu modelo (HP Support Assistant ou support.hp.com/drivers)."),
         L("Read the BIOS release notes; update only if it fixes something you have or a security issue.",
           "Leia as notas da BIOS; atualize só se corrigir algo que você tem ou uma falha de segurança."),
         L("Plugged in, nothing else open, never interrupt it.", "Na tomada, nada mais aberto, nunca interrompa.")],
        L("VOLT shows the new BIOS version.", "O VOLT mostra a versão nova da BIOS."),
        L("Fixes and security; no FPS change expected.", "Correções e segurança; sem mudança de FPS esperada."),
        effort=3, reboot=True, links=[{"label": "HP drivers", "url": ADV_LINKS["hp_drivers"]}], risk="medium")),
    ("secure_boot_certs", _adv_simple(
        "secure_boot_certs", ("FW-5",), L("Secure Boot 2023 certificates", "Certificados do Secure Boot 2023"),
        L("The 2011 Secure Boot certificates expired in 2026. Without the 2023 ones the PC still boots but stops getting "
          "boot security updates, and FACEIT needs Secure Boot healthy.",
          "Os certificados de Secure Boot de 2011 venceram em 2026. Sem os de 2023 o PC continua ligando, mas para de "
          "receber atualizações de segurança de boot, e o FACEIT precisa do Secure Boot em ordem."),
        [L("Install every Windows Update, including optional ones, and restart twice.",
           "Instale todas as atualizações do Windows, inclusive as opcionais, e reinicie duas vezes."),
         L("Keep the HP BIOS current; never clear the Secure Boot keys by hand.",
           "Mantenha a BIOS da HP em dia; nunca apague as chaves do Secure Boot na mão.")],
        L("VOLT reads UEFICA2023Status = Updated.", "O VOLT lê UEFICA2023Status = Updated."),
        L("Security; no FPS change.", "Segurança; sem mudança de FPS."), sevs=("minor", "major", "unknown"),
        links=[{"label": "Microsoft", "url": ADV_LINKS["secure_boot"]}])),
    ("ram_pair", _adv_simple(
        "ram_pair", ("RAM-2", "RAM-1"), L("Matched RAM pair (only if you buy RAM)", "Par de RAM igual (só se for comprar)"),
        L("Different-size sticks leave part of the memory in single channel.",
          "Pentes de tamanhos diferentes deixam parte da memória em single-channel."),
        [L("Buy two equal DDR5 SODIMMs (2 x 16 GB or 2 x 32 GB). DDR5-5600 works and runs at 5200 on this CPU.",
           "Compre dois pentes DDR5 SODIMM iguais (2 x 16 GB ou 2 x 32 GB). DDR5-5600 funciona e roda a 5200 nesta CPU."),
         L("Or replace only the 8 GB stick with a 32 GB one matching the other.",
           "Ou troque só o pente de 8 GB por um de 32 GB igual ao outro.")],
        L("VOLT scans again: dual channel, symmetric.", "O VOLT verifica de novo: dual-channel, simétrico."),
        L("Estimated 0 to 5% avg FPS in CPU-bound games.", "Estimado 0 a 5% de FPS médio em jogos limitados pela CPU."),
        effort=4, basis="estimated")),
    ("mouse_polling", _adv_simple(
        "mouse_polling", (), L("Mouse polling rate and Motion Sync", "Taxa de polling do mouse e Motion Sync"),
        L("CS2 and Valorant read the mouse raw, so Windows pointer settings do not matter there. What matters is the "
          "mouse's own software.", "CS2 e Valorant leem o mouse direto (raw), então as configurações de ponteiro do Windows "
          "não importam lá. O que importa é o software do próprio mouse."),
        [L("In the mouse app (VXE: ATK HUB), use 1000 Hz polling; try 2000 Hz or more only if a VOLT capture shows no "
           "1% low loss on this laptop CPU.", "No app do mouse (VXE: ATK HUB), use polling de 1000 Hz; teste 2000 Hz ou mais "
           "só se uma captura do VOLT não mostrar perda no 1% low nesta CPU de notebook."),
         L("Motion Sync smooths tracking but adds a small delay; leave it off for the lowest latency.",
           "O Motion Sync suaviza o rastreio, mas adiciona um pequeno atraso; deixe desligado para a menor latência.")],
        L("Feel plus a VOLT capture (1% low) at each polling rate.", "Sensação mais uma captura do VOLT (1% low) em cada taxa."),
        L("Sub-millisecond latency differences (estimated).", "Diferenças de latência abaixo de 1 ms (estimado)."),
        basis="estimated")),
    ("av_leftovers", _adv_simple(
        "av_leftovers", ("SEC-1",), L("Antivirus: keep exactly one", "Antivírus: mantenha só um"),
        L("Two active antivirus products slow each other; none at all is a risk.",
          "Dois antivírus ativos se atrapalham; nenhum é um risco."),
        [L("Keep Microsoft Defender unless you pay for another one.", "Mantenha o Microsoft Defender, a menos que pague "
                                                                       "outro."),
         L("Remove old antivirus with the vendor's removal tool, then restart.",
           "Remova antivírus antigo com a ferramenta de remoção do fabricante e reinicie."),
         L("VPN clients (Sophos Connect, OpenVPN, Windscribe) are not antivirus.",
           "Clientes de VPN (Sophos Connect, OpenVPN, Windscribe) não são antivírus.")],
        L("VOLT scans again: one active, up to date.", "O VOLT verifica de novo: um ativo e atualizado."),
        L("Security and less disk activity.", "Segurança e menos atividade de disco."))),
    ("windows_update", _adv_simple(
        "windows_update", ("WIN-1",), L("Install the latest Windows update", "Instale a última atualização do Windows"),
        L("Security fixes arrive every month (Patch Tuesday).", "Correções de segurança chegam todo mês (Patch Tuesday)."),
        [L("Settings > Windows Update > Check for updates; install and restart.",
           "Configurações > Windows Update > Verificar atualizações; instale e reinicie.")],
        L("VOLT reads the new build number.", "O VOLT lê o novo número de build."),
        L("Security; no FPS change.", "Segurança; sem mudança de FPS."), sevs=("minor", "major", "unknown"),
        links=[{"label": "Windows 11 release information", "url": ADV_LINKS["win_release"]}])),
    ("restart", _adv_simple(
        "restart", ("WIN-2",), L("Restart Windows", "Reinicie o Windows"),
        L("Updates are waiting for a restart.", "Atualizações estão esperando um reinício."),
        [L("Start > Power > Restart (Shut down is not a real restart with Fast Startup on).",
           "Iniciar > Energia > Reiniciar (Desligar não é um reinício de verdade com a Inicialização Rápida ligada).")],
        L("VOLT scans again: no restart pending.", "O VOLT verifica de novo: nenhum reinício pendente."),
        L("Finishes updates.", "Termina as atualizações."), reboot=True)),
    ("charger", _adv_simple(
        "charger", ("PWR-2",), L("Use the original charger", "Use o carregador original"),
        L("On battery or USB-C power the laptop holds CPU and GPU back.",
          "Na bateria ou na USB-C o notebook segura CPU e GPU."),
        [L("Plug in HP's barrel charger (230 W class for this model) before gaming or testing.",
           "Ligue o carregador de plugue redondo da HP (classe 230 W neste modelo) antes de jogar ou testar.")],
        L("VOLT shows 'on AC'.", "O VOLT mostra 'na tomada'."), L("Full power available.", "Potência total disponível."))),
    ("faceit_requirements", _adv_simple(
        "faceit_requirements", ("WIN-8", "FW-2", "FW-3"), L("FACEIT / Vanguard requirements", "Requisitos do FACEIT / Vanguard"),
        L("FACEIT requires TPM 2.0, Secure Boot, VBS and IOMMU, and may require Memory Integrity.",
          "O FACEIT exige TPM 2.0, Secure Boot, VBS e IOMMU, e pode exigir a Integridade de Memória."),
        [L("Windows Security > Device security > Core isolation: Memory integrity On.",
           "Segurança do Windows > Segurança do dispositivo > Isolamento de núcleo: Integridade de memória Ligada."),
         L("BIOS (F10): Secure Boot enabled, virtualization (VT-x/VT-d) enabled.",
           "BIOS (F10): Secure Boot ativado, virtualização (VT-x/VT-d) ativada.")],
        L("VOLT scans again: VBS running, Secure Boot on.", "O VOLT verifica de novo: VBS rodando, Secure Boot ligado."),
        L("Lets the anti-cheat run.", "Deixa o anti-cheat rodar."), sevs=("critical", "major", "minor"),
        links=[{"label": "FACEIT", "url": ADV_LINKS["faceit"]}])),
    ("hvci_tradeoff", _adv_simple(
        "hvci_tradeoff", ("WIN-8",), L("Memory Integrity: the trade-off", "Integridade de Memória: o custo-benefício"),
        L("Memory Integrity blocks malicious drivers. It can cost a little FPS in some games (less on CPUs with MBEC, like "
          "yours). FACEIT and Vanguard require it.", "A Integridade de Memória bloqueia drivers maliciosos. Pode custar um "
          "pouco de FPS em alguns jogos (menos em CPUs com MBEC, como a sua). FACEIT e Vanguard exigem."),
        [L("VOLT never turns it off. If you decide to, it is in Windows Security > Device security > Core isolation, and "
           "you must turn it back on before playing FACEIT or Valorant.",
           "O VOLT nunca desliga. Se você decidir desligar, fica em Segurança do Windows > Segurança do dispositivo > "
           "Isolamento de núcleo, e precisa religar antes de jogar FACEIT ou Valorant.")],
        L("A/B across restarts with the same capture.", "A/B entre reinícios com a mesma captura."),
        L("Estimated 0 to 5% avg FPS.", "Estimado 0 a 5% de FPS médio."), basis="estimated")),
    ("backup_now", _adv_simple(
        "backup_now", ("STO-2", "EVT-4"), L("Back up and check the SSD", "Faça backup e verifique o SSD"),
        L("The drive reported errors.", "O disco reportou erros."),
        [L("Copy important files to OneDrive or an external drive now.", "Copie os arquivos importantes para o OneDrive "
                                                                           "ou um disco externo agora."),
         L("Run the deep scan again in a few days and compare.", "Rode a verificação completa de novo em alguns dias e "
                                                                 "compare.")],
        L("No new disk events.", "Nenhum evento novo de disco."), L("Protects your data.", "Protege seus dados."))),
    ("whea_errors", _adv_simple(
        "whea_errors", ("EVT-1",), L("Hardware errors (WHEA)", "Erros de hardware (WHEA)"),
        L("Windows logged hardware errors; the classic cause is an undervolt or overclock.",
          "O Windows registrou erros de hardware; a causa clássica é undervolt ou overclock."),
        [L("Undo any CPU or GPU undervolt/overclock (Afterburner, XTU).", "Desfaça qualquer undervolt/overclock de CPU ou GPU "
                                                                          "(Afterburner, XTU)."),
         L("Update the BIOS and chipset drivers; run VOLT's RAM stress.", "Atualize a BIOS e os drivers de chipset; rode o "
                                                                          "estresse de RAM do VOLT.")],
        L("No new WHEA events in the next deep scan.", "Nenhum evento WHEA novo na próxima verificação completa."),
        L("Stability.", "Estabilidade."))),
    ("bsod_help", _adv_simple(
        "bsod_help", ("EVT-2",), L("Blue screens: what the codes mean", "Telas azuis: o que os códigos significam"),
        L("Each blue screen has a stop code that points to the cause.", "Cada tela azul tem um código que aponta a causa."),
        [L("0x116/0x117: GPU driver timeout: clean driver install, undo GPU overclock.",
           "0x116/0x117: tempo esgotado do driver de vídeo: instalação limpa, desfazer overclock da GPU."),
         L("0x124: hardware error: see WHEA. 0x133: a driver hogging the CPU: update drivers.",
           "0x124: erro de hardware: veja WHEA. 0x133: um driver segurando a CPU: atualize os drivers."),
         L("Send VOLT's report bundle to Claude with the codes.", "Mande o relatório do VOLT para o Claude com os códigos.")],
        L("No new crashes in 30 days.", "Nenhum travamento novo em 30 dias."), L("Stability.", "Estabilidade."))),
    ("secure_boot_on", _adv_simple(
        "secure_boot_on", ("FW-2",), L("Turn Secure Boot on", "Ligue o Secure Boot"),
        L("FACEIT, Vanguard and new Call of Duty / Battlefield games need Secure Boot.",
          "FACEIT, Vanguard e os Call of Duty / Battlefield novos precisam do Secure Boot."),
        [L("BIOS (F10) > Security / Boot Options: Secure Boot Enabled; keep HP's default keys.",
           "BIOS (F10) > Security / Boot Options: Secure Boot Enabled; mantenha as chaves padrão da HP.")],
        L("VOLT reads Secure Boot on.", "O VOLT lê Secure Boot ligado."), L("Anti-cheat compatibility.", "Compatibilidade "
                                                                              "com anti-cheat."),
        effort=3, reboot=True)),
])


def adv_guide(gid, scan=None, profile="competitive"):
    """One guide by id, with every guide shown even if its check is fine (ctx all=True)."""
    scan = scan if scan is not None else scan_latest()
    ctx = _adv_ctx(scan, profile, include_all=True)
    fn = ADV_GUIDES.get(gid)
    if not fn:
        return None
    try:
        return fn(scan or {}, ctx)
    except Exception:
        log_exc("advisor guide %s" % gid)
        return None


def adv_guides(scan=None, profile="competitive"):
    """Guides that apply to this PC (from the scan)."""
    scan = scan if scan is not None else scan_latest()
    ctx = _adv_ctx(scan, profile)
    out = []
    for gid, fn in ADV_GUIDES.items():
        try:
            g = fn(scan or {}, ctx)
        except Exception:
            log_exc("advisor guide %s" % gid)
            g = None
        if g:
            out.append(g)
    return out


def _adv_ctx(scan, profile, include_all=False, cat=None):
    cat = _adv_catalog(scan) if cat is None else cat
    rt, _c = _adv_routing(scan)
    return {"profile": profile, "all": include_all, "cat_ids": set(i["id"] for i in cat), "hp_ref": _adv_hp_ref(cat),
            "gsync": rt.get("case") == "ok"}


# ---------------------------------------------------------------------------
# Per-game advice
# ---------------------------------------------------------------------------

def adv_game_advice(scan=None, profile="competitive"):
    """Advice for the detected competitive games (CS2, Deadlock, Valorant, Rocket League)."""
    scan = scan if scan is not None else scan_latest()
    games = ((scan or {}).get("facts") or {}).get("games") or []
    hz = _adv_gaming_hz(scan)
    cap = adv_fps_cap(hz) or {"cap": 0, "reflex_auto": 0, "exact": 0}
    rt, _c = _adv_routing(scan)
    gs = rt.get("case") == "ok"
    out = []
    for gid, name, appid, exes, rx in ADV_GAMES:
        hit = None
        for g in games:
            exe = os.path.basename(str(g.get("exe") or "").replace("\\", "/")).lower()
            if (appid and str(g.get("appid") or "") == appid) or exe in exes or re.search(rx, str(g.get("name") or ""), re.I):
                hit = g
                break
        if not hit:
            continue
        a = {"id": gid, "name": name, "detected": True, "appid": appid, "exe": hit.get("exe"),
             "gpu_pref": hit.get("gpu_pref"), "refresh": hz, "cap_value": cap["cap"], "tips": []}
        cap_en = ("G-SYNC on + driver V-SYNC on + Reflex: about %d fps by itself, or set %d." % (cap["reflex_auto"], cap["cap"])
                  if gs else "Today (no G-SYNC on the Intel-wired screen): uncapped with Reflex, or %d for less heat. "
                  "After the HDMI swap with G-SYNC: %d." % (cap["cap"], cap["cap"]))
        cap_pt = ("G-SYNC ligado + V-SYNC do driver ligado + Reflex: cerca de %d fps sozinho, ou defina %d." % (
            cap["reflex_auto"], cap["cap"]) if gs else "Hoje (sem G-SYNC na tela ligada à Intel): sem limite com Reflex, "
            "ou %d para menos calor. Depois da troca para o HDMI com G-SYNC: %d." % (cap["cap"], cap["cap"]))
        if gid == "cs2":
            a["reflex"] = L("NVIDIA Reflex: Enabled. Try 'Enabled + Boost' only with a VOLT A/B (on a laptop Boost uses power "
                            "the CPU needs in CS2).", "NVIDIA Reflex: Ativado. Teste 'Ativado + Boost' só com A/B no VOLT (no "
                            "notebook o Boost usa energia que a CPU precisa no CS2).")
            a["cap"] = L("fps_max (console or launch option +fps_max %d). %s" % (cap["cap"], cap_en),
                         "fps_max (console ou opção de inicialização +fps_max %d). %s" % (cap["cap"], cap_pt))
            a["raw_input"] = L("CS2 always reads the mouse raw: Windows pointer speed and 'Enhance pointer precision' have no "
                               "effect in game. Sensitivity = in-game value x mouse DPI.",
                               "O CS2 sempre lê o mouse direto (raw): velocidade do ponteiro e 'Aumentar precisão do "
                               "ponteiro' do Windows não fazem efeito no jogo. Sensibilidade = valor no jogo x DPI do mouse.")
            a["tips"] = [L("In-game V-Sync off. Boost Player Contrast on.", "V-Sync do jogo desligado. Boost Player Contrast "
                                                                             "ligado."),
                         L("Launch options that do nothing in CS2: -novid, -tickrate, -threads, -high. -vulkan only after an A/B.",
                           "Opções de inicialização que não fazem nada no CS2: -novid, -tickrate, -threads, -high. -vulkan "
                           "só depois de um A/B."),
                         L("FACEIT needs VBS, Secure Boot and TPM: VOLT keeps them on.", "O FACEIT precisa de VBS, Secure "
                           "Boot e TPM: o VOLT mantém ligados.")]
        elif gid == "deadlock":
            a["reflex"] = L("Use Reflex if the Video menu offers it (Source 2, like CS2).",
                            "Use o Reflex se o menu de Vídeo oferecer (Source 2, como o CS2).")
            a["cap"] = L("fps_max %d in the console. %s" % (cap["cap"], cap_en), "fps_max %d no console. %s" % (cap["cap"], cap_pt))
            a["raw_input"] = L("Source 2 reads the mouse raw; Windows pointer settings do not matter.",
                               "O Source 2 lê o mouse direto (raw); as configurações de ponteiro do Windows não importam.")
            a["tips"] = [L("Team fights are CPU heavy: the HP Performance mode A/B matters most here.",
                           "As lutas em equipe pesam na CPU: o A/B do Modo Desempenho da HP importa mais aqui.")]
        elif gid == "valorant":
            a["reflex"] = L("NVIDIA Reflex: On + Boost.", "NVIDIA Reflex: Ligado + Boost.")
            a["cap"] = L("Limit FPS Always: %d. %s" % (cap["cap"], cap_en), "Limitar FPS Sempre: %d. %s" % (cap["cap"], cap_pt))
            a["raw_input"] = L("Raw Input Buffer: On. Windows pointer settings do not matter in game.",
                               "Raw Input Buffer: Ligado. As configurações de ponteiro do Windows não importam no jogo.")
            a["tips"] = [L("Multithreaded Rendering On; V-Sync Off; Vanguard requires VBS/Memory Integrity, TPM and Secure Boot.",
                           "Renderização multithread Ligada; V-Sync Desligado; o Vanguard exige VBS/Integridade de Memória, "
                           "TPM e Secure Boot.")]
        elif gid == "rocketleague":
            a["reflex"] = L("No Reflex: NVIDIA Low Latency Mode Ultra if you run uncapped above %d fps, otherwise On + an "
                            "in-game cap." % hz, "Sem Reflex: Modo de baixa latência Ultra se rodar sem limite acima de %d "
                            "fps, senão Ligado + limite no jogo." % hz)
            a["cap"] = L("In-game Max FPS: the option closest to %d without going over, or Uncapped." % cap["cap"],
                         "Max FPS do jogo: a opção mais próxima de %d sem passar, ou Uncapped." % cap["cap"])
            a["raw_input"] = L("Usually played with a controller: Windows mouse settings do not matter.",
                               "Normalmente jogado com controle: as configurações de mouse do Windows não importam.")
            a["tips"] = [L("V-Sync off in game.", "V-Sync desligado no jogo.")]
        if profile == "quiet":
            a["tips"].append(L("Quiet profile: a cap of %d fps keeps fans lower." % min(cap["cap"] or 120, 120),
                               "Perfil silencioso: limite de %d fps deixa as ventoinhas mais baixas." % min(cap["cap"] or 120, 120)))
        out.append(a)
    return out


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

ADV_METRIC = {"avg_fps": L("avg FPS", "FPS médio"), "low1_fps": L("1% low FPS", "FPS 1% low"),
              "p1_low": L("1% low FPS", "FPS 1% low"), "cpu_sustained_clock": L("sustained CPU clock", "clock sustentado da CPU"),
              "pc_latency_ms": L("PC latency", "latência do PC"), "frametime_ms": L("frame time", "tempo de quadro"),
              "disk_free_gb": L("free disk space", "espaço livre"), "sleep_precision_ms": L("timer precision", "precisão do timer"),
              "nic_latency_us": L("network card latency", "latência da placa de rede")}
ADV_B2_GUIDE_MAP = {"guide_bios": "bios_update", "guide_display_cable": "display_cable", "guide_mux": "mux_discrete",
                    "guide_nvidia_app": "nvidia_app_baseline", "guide_nvidia_driver": "nvidia_driver",
                    "guide_ram_pair": "ram_pair", "guide_recycle_bin": "recycle_bin", "guide_reflex_cap": "reflex_cap",
                    "guide_secure_boot_2023": "secure_boot_certs", "guide_wsl_shutdown": "wsl_shutdown",
                    "guide_mouse_polling": "mouse_polling"}
ADV_GROUP_TITLE = {
    "game_gpu_pref": L("Run each detected game on the RTX", "Rodar cada jogo detectado na RTX"),
    "fse_off": L("Fullscreen optimizations off, per game (verify with PresentMon)", "Otimizações de tela cheia desligadas, "
                 "por jogo (confira com PresentMon)"),
    "startup": L("Programs kept out of Windows startup", "Programas fora da inicialização do Windows"),
    "service": L("Services set to Manual", "Serviços em Manual"),
}
ADV_QUIET_SKIP = re.compile(r"fan_max|perf_mode|hp_perf|power_mode_best|cpu_epp|timer_res")
ADV_PROFILE_TAGS = {"competitive": ("competitive", "recommended", "balanced"), "balanced": ("balanced", "recommended"),
                    "quiet": ("quiet", "recommended")}


def _adv_done(item):
    return item.get("state_simple") == "on" or item.get("state") in ("on", "at_target")


def _adv_usable(item):
    """Catalog items the plan may propose: real changes, applicable, not NO/placebo, not hidden or dismissed."""
    if item.get("kind") in ("info", "guide") or str(item.get("verdict") or "").upper() in ("NO", "GUIDE"):
        return False
    if item.get("hidden") or item.get("dismissed") or item.get("placebo") or not item.get("applicable", True):
        return False
    return item.get("state_simple") != "na" and item.get("state") != "na"


def _adv_item_expected(item):
    m = item.get("measured")
    if m and m.get("delta_pct") is not None:
        return "measured", L("Measured on your PC: %+.1f%% %s (CI %s to %s, n=%s)" % (
            m["delta_pct"], m.get("metric", ""), m.get("ci_low"), m.get("ci_high"), m.get("n")),
            "Medido no seu PC: %+.1f%% %s (IC %s a %s, n=%s)" % (m["delta_pct"], m.get("metric", ""), m.get("ci_low"),
                                                              m.get("ci_high"), m.get("n")))
    e = item.get("expected") or {}
    b = str(e.get("basis") or "").lower()
    basis = "exact" if b == "exact" else ("measured" if b == "measured" else "estimated")
    gt = item.get("gain_text")
    if isinstance(gt, dict) and gt.get("en"):
        return basis, gt
    note = e.get("note") if isinstance(e.get("note"), dict) else None
    lo, hi = e.get("low"), e.get("high")
    met = ADV_METRIC.get(e.get("metric"), L(str(e.get("metric") or "").replace("_", " ")))
    unit = e.get("unit") or ""
    unit = unit if unit == "%" else (" " + unit if unit else "")
    if lo is not None and hi is not None:
        if safe_float(lo, 0) > safe_float(hi, 0):
            en, pt = "%s: from %s%s to %s%s" % (met["en"], lo, unit, hi, unit), "%s: de %s%s para %s%s" % (met["pt"], lo, unit, hi, unit)
        else:
            en, pt = "Estimated %s to %s%s %s" % (lo, hi, unit, met["en"]), "Estimado %s a %s%s de %s" % (lo, hi, unit, met["pt"])
        if note:
            en, pt = en + ". " + note.get("en", ""), pt + ". " + note.get("pt", "")
        return basis, L(en, pt)
    if note:
        return basis, note
    return "none", L("No measurable gain expected", "Sem ganho mensurável esperado")


def _adv_risk(item):
    r = item.get("risk")
    return (r.get("level") or "low") if isinstance(r, dict) else (r or "low")


def _adv_from_catalog(item, auto, source):
    basis, exp = _adv_item_expected(item)
    return {"kind": "tweak", "ref": item["id"], "ids": [item["id"]], "title": item.get("name") or L(item["id"]),
            "why": item.get("why") or L(""), "param": item.get("param"), "expected": exp, "basis": basis,
            "risk": _adv_risk(item), "reboot": bool(item.get("reboot")), "auto": bool(auto), "checked": bool(auto),
            "effort": 1, "state": item.get("state_simple") or item.get("state"), "anticheat": item.get("anticheat"),
            "source": source, "linked": True, "experimental": bool(item.get("experimental")), "steps": [],
            "verify": None, "links": [], "children": []}


def _adv_from_guide(g, source):
    return {"kind": "guide", "ref": g["id"], "ids": [], "title": g["title"], "why": g["why"], "param": g.get("param"),
            "expected": g["expected"], "basis": g.get("basis", "none"), "risk": g.get("risk", "none"),
            "reboot": bool(g.get("reboot")), "auto": False, "checked": False, "effort": g.get("effort", 2),
            "source": source, "steps": g.get("steps") or [], "verify": g.get("verify"), "links": g.get("links") or [],
            "experimental": bool(g.get("experimental")), "children": []}


def _adv_from_b2_guide(item):
    gd = item.get("guide") if isinstance(item.get("guide"), dict) else {}
    basis, exp = _adv_item_expected(item)
    return {"kind": "guide", "ref": item["id"], "ids": [], "title": item.get("name") or L(item["id"]),
            "why": item.get("why") or L(""), "param": item.get("param"), "expected": exp, "basis": basis,
            "risk": _adv_risk(item), "reboot": bool(item.get("reboot")), "auto": False, "checked": False, "effort": 2,
            "source": "catalog", "steps": gd.get("steps") or [], "verify": gd.get("verify"),
            "links": [{"label": x.get("title") or x.get("label"), "url": x.get("url")} for x in gd.get("links") or []
                      if isinstance(x, dict)], "experimental": False, "children": []}


def _adv_profile_ok(item, profile, hp_ref):
    if profile == "quiet" and (item.get("id") == hp_ref or ADV_QUIET_SKIP.search(str(item.get("id") or ""))
                               or item.get("experimental")):
        return False
    profs = item.get("profiles") or []
    if not profs:
        return True
    return any(t in profs for t in ADV_PROFILE_TAGS.get(profile, (profile,)))


def _adv_family(item):
    fam = item.get("family")
    if fam:
        return fam
    iid = str(item.get("id") or "")
    return iid.split(":", 1)[0] if ":" in iid else None


def adv_plan(scan, profile="competitive"):
    """Ordered plan for this PC. Decision first: the scan's top actions (biggest lever), then AUTO catalog items
    (pre-checked), then guides, then OFFER items (unchecked), then purchases. Per-game / per-entry catalog items are
    grouped into one plan item whose 'ids' lists every catalog id it covers. Nothing is applied here."""
    profile = profile if profile in ADV_PROFILES else "competitive"
    scan = scan if scan is not None else scan_latest()
    cat = _adv_catalog(scan)
    idx = dict((i["id"], i) for i in cat)
    ctx = _adv_ctx(scan, profile, cat=cat)
    hp_ref = ctx["hp_ref"]
    guides = collections.OrderedDict((g["id"], g) for g in adv_guides(scan, profile) if g)
    items, seen = [], set()

    def add(it):
        key = (it["kind"], it["ref"])
        if key in seen:
            return None
        seen.add(key)
        items.append(it)
        return it

    def usable(i):
        return _adv_usable(i) and not _adv_done(i) and _adv_profile_ok(i, profile, hp_ref)

    # 1. decision first: the health scan's top actions
    for a in (scan or {}).get("top_actions") or []:
        kind, ref, src = a.get("kind"), a.get("ref"), "health:%s" % a.get("check")
        if safe_int(a.get("effort"), 1) >= 4:
            continue                      # purchases go last
        if kind == "tweak" and ref in idx:
            it = idx[ref]
            if usable(it):
                p = _adv_from_catalog(it, bool(it.get("auto_safe")) and not it.get("experimental"), src)
                p["why"] = a.get("why") or p["why"]
                add(p)
        elif kind == "tweak":
            if not (profile == "quiet" and ref == hp_ref) and ref != hp_ref:
                add({"kind": "tweak", "ref": ref, "ids": [ref], "title": a.get("title"), "why": a.get("why"),
                     "param": a.get("param"), "expected": a.get("gain"), "basis": a.get("basis"), "risk": "low",
                     "reboot": False, "auto": False, "checked": False, "effort": a.get("effort", 1), "source": src,
                     "linked": False, "steps": [], "verify": None, "links": [], "children": [],
                     "note": L("This catalog item is not in this VOLT build.", "Este item do catálogo não está nesta "
                               "versão do VOLT.")})
        elif kind == "guide":
            g = guides.get(ref) or adv_guide(ref, scan, profile)
            if g:
                add(_adv_from_guide(g, src))
        elif kind == "fix":
            add({"kind": "fix", "ref": ref, "ids": [], "title": a.get("title"), "why": a.get("why"), "param": a.get("param"),
                 "expected": a.get("gain"), "basis": a.get("basis"), "risk": "low", "reboot": False, "auto": False,
                 "checked": False, "effort": a.get("effort", 1), "source": src, "steps": [], "verify": None,
                 "links": [], "children": []})
        if ref == hp_ref and "hp_perf_ab" in guides:
            add(_adv_from_guide(guides["hp_perf_ab"], src))
    # 2 and 4: catalog items, per-instance families grouped
    def catalog_pass(auto_wanted):
        fams = collections.OrderedDict()
        singles = []
        for i in cat:
            if not usable(i) or bool(i.get("auto_safe")) != auto_wanted:
                continue
            if auto_wanted and (i.get("experimental") or i["id"] == hp_ref):
                continue
            fam = _adv_family(i)
            if fam and fam != i["id"]:
                fams.setdefault(fam, []).append(i)
            else:
                singles.append(i)
        singles.sort(key=lambda i: safe_float(i.get("rank"), 1e9))
        for i in singles:
            add(_adv_from_catalog(i, auto_wanted, "catalog"))
        for fam, kids in fams.items():
            host = next((x for x in items if x["kind"] == "tweak" and x["ref"] == fam), None)
            if host is not None:
                for k in kids:
                    if k["id"] not in host["ids"]:
                        host["ids"].append(k["id"])
                        host["children"].append({"id": k["id"], "title": k.get("name")})
                if auto_wanted and not host.get("experimental"):
                    host["auto"] = host["checked"] = True
                continue
            g = _adv_from_catalog(kids[0], auto_wanted, "catalog")
            g["ref"] = "group:%s:%s" % (fam, "auto" if auto_wanted else "offer")
            g["ids"] = [k["id"] for k in kids]
            g["children"] = [{"id": k["id"], "title": k.get("name")} for k in kids]
            base = ADV_GROUP_TITLE.get(fam)
            g["title"] = L("%s (%d)" % (base["en"], len(kids)), "%s (%d)" % (base["pt"], len(kids))) if base else L(
                "%s (+%d)" % ((kids[0].get("name") or L(fam))["en"], len(kids) - 1),
                "%s (+%d)" % ((kids[0].get("name") or L(fam))["pt"], len(kids) - 1))
            add(g)
    catalog_pass(True)
    # 3. guides (headline first, then baseline, Reflex, the rest; purchases last), plus B2 guides not covered by mine
    order = ["display_cable", "mux_discrete", "hp_perf_ab", "nvidia_driver", "nvidia_app_baseline", "reflex_cap"]
    for gid in order + [g for g in guides if g not in order and g != "ram_pair"]:
        if gid in guides:
            add(_adv_from_guide(guides[gid], "advisor"))
    for i in cat:
        if (i.get("kind") == "guide" or str(i.get("verdict") or "").upper() == "GUIDE") and i["id"] not in ADV_B2_GUIDE_MAP \
                and i.get("applicable", True) and not i.get("hidden") and not i.get("dismissed"):
            add(_adv_from_b2_guide(i))
    catalog_pass(False)
    if "ram_pair" in guides:
        add(_adv_from_guide(guides["ram_pair"], "advisor"))
    for n, it in enumerate(items):
        it["order"] = n + 1
    return items


def adv_plan_view(scan=None, profile="competitive"):
    """What GET /api/plan returns: plan items plus per-game advice, the fps cap and context."""
    profile = profile if profile in ADV_PROFILES else "competitive"
    scan = scan if scan is not None else scan_latest()
    items = adv_plan(scan, profile)
    cat = _adv_catalog(scan)
    hz = _adv_gaming_hz(scan)
    return {"profile": profile, "profiles": [{"id": k, "label": v} for k, v in ADV_PROFILES.items()],
            "items": items, "games": adv_game_advice(scan, profile), "fps_cap": adv_fps_cap(hz),
            "already_ok": [{"id": i["id"], "title": i.get("name")} for i in cat if _adv_done(i)],
            "scan_when": (scan or {}).get("when"), "verdict": (scan or {}).get("verdict"),
            "note": None if scan else L("Run a scan first: the plan is generic without it.",
                                        "Rode uma verificação antes: sem ela o plano é genérico.")}


@route("GET", "/api/plan")
def api_adv_plan(req):
    q = getattr(req, "query", None)
    q = q if isinstance(q, dict) else {}
    prof = str(q.get("profile") or settings_get("profile", "competitive"))
    if prof not in ADV_PROFILES:
        raise ApiError(400, L("Unknown profile", "Perfil desconhecido"), prof)
    return adv_plan_view(None, prof)


@route("GET", "/api/guides")
def api_adv_guides(req):
    q = getattr(req, "query", None)
    q = q if isinstance(q, dict) else {}
    if q.get("id"):
        g = adv_guide(str(q.get("id")))
        if not g:
            raise ApiError(404, L("Guide not found", "Guia não encontrado"))
        return g
    return {"items": adv_guides(None, str(q.get("profile") or "competitive"))}


