# ===========================================================================
# MODULE 84_healthscan.py  --  component health scan ("varredura de erros em componentes")
# ===========================================================================
# Read-only. Reuses event_signals / drives_info / probe_battery_health / hw_detect / display_paths /
# health_nv_driver_eval from the earlier modules and adds only what they do not read: per-exe app crashes
# (1000/1002), MemoryDiagnostics-Results and problem devices. collect -> raw dict, evaluate(raw) -> result (pure).

HS_DAYS = 30
HS_BUDGET_S = {False: 20.0, True: 60.0}
HS_WEIGHTS = {"gpu": 18, "system": 18, "disk": 16, "cpu": 12, "ram": 12, "thermal": 8, "battery": 6,
              "drivers": 6, "display": 4}
HS_ORDER = ["cpu", "gpu", "ram", "disk", "battery", "thermal", "system", "drivers", "display"]
HS_COMP_NAMES = {
    "cpu": L("Processor", "Processador"), "gpu": L("Graphics card", "Placa de vídeo"),
    "ram": L("Memory (RAM)", "Memória (RAM)"), "disk": L("Storage", "Armazenamento"),
    "battery": L("Battery", "Bateria"), "thermal": L("Temperatures", "Temperaturas"),
    "system": L("System stability", "Estabilidade do sistema"), "drivers": L("Drivers", "Drivers"),
    "display": L("Display", "Tela")}
HS_POINTS = {"ok": 100.0, "warn": 55.0, "bad": 5.0, "unknown": 50.0}   # unknown is never worth "ok"
_HS_LOCK = threading.Lock()


class _HsCancel(Exception):
    pass


def _hs_dir():
    return os.path.join(DATA_DIR, "healthscan")


# ---------------------------------------------------------------------------
# Event XML (wevtutil qe ... /f:xml prints bare <Event> elements, no root)
# ---------------------------------------------------------------------------

def hs_xpath(ids, days=HS_DAYS, provider=None):
    """XPath for wevtutil /q: event ids within the last N days (+ optional provider)."""
    idq = " or ".join("EventID=%d" % int(i) for i in ids)
    prov = "Provider[@Name='%s'] and " % provider if provider else ""
    return "*[System[%s(%s) and TimeCreated[timediff(@SystemTime) <= %d]]]" % (prov, idq, int(days) * 86400000)


def hs_parse_events_xml(text):
    """[{id, provider, level, t, data:[str], named:{name:str}, text}] from wevtutil /f:xml output (bare events)."""
    import xml.etree.ElementTree as ET
    s = re.sub(r"<\?xml[^>]*\?>", "", str(text or ""))
    if "<Event" not in s:
        return []
    try:
        root = ET.fromstring("<Events>%s</Events>" % s)
    except ET.ParseError:
        return []
    tag = lambda e: e.tag.rsplit("}", 1)[-1]
    out = []
    for ev in root:
        if tag(ev) != "Event":
            continue
        row = {"id": 0, "provider": "", "level": 0, "t": None, "data": [], "named": {}, "text": ""}
        for sec in ev:
            st = tag(sec)
            if st == "System":
                for c in sec:
                    ct = tag(c)
                    if ct == "EventID":
                        row["id"] = safe_int((c.text or "").strip(), 0) or 0
                    elif ct == "Provider":
                        row["provider"] = c.get("Name") or ""
                    elif ct == "Level":
                        row["level"] = safe_int((c.text or "").strip(), 0) or 0
                    elif ct == "TimeCreated":
                        row["t"] = c.get("SystemTime")
            elif st in ("EventData", "UserData"):
                for c in sec.iter():
                    if tag(c) == "Data":
                        v = (c.text or "").strip()
                        row["data"].append(v)
                        if c.get("Name"):
                            row["named"][c.get("Name")] = v
            elif st == "RenderingInfo":
                for c in sec:
                    if tag(c) == "Message":
                        row["text"] = (c.text or "").strip()
        out.append(row)
    return out


def hs_group_crashes(events, game_exes=None):
    """Group Application Error 1000 / Application Hang 1002 by exe -> [{exe, n, crashes, hangs, game, last}] desc."""
    games = set(x.lower() for x in (game_exes or []))
    acc = {}
    for e in events:
        if e.get("id") not in (1000, 1002):
            continue
        exe = (e.get("data") or [""])[0].strip().replace("\\", "/").rsplit("/", 1)[-1]
        if not exe:
            continue
        a = acc.setdefault(exe.lower(), {"exe": exe, "crashes": 0, "hangs": 0, "last": None})
        a["crashes" if e["id"] == 1000 else "hangs"] += 1
        if e.get("t") and (a["last"] is None or e["t"] > a["last"]):
            a["last"] = e["t"]
    out = []
    for k, a in acc.items():
        a["n"] = a["crashes"] + a["hangs"]
        a["game"] = k in games
        out.append(a)
    out.sort(key=lambda a: (-a["n"], a["exe"].lower()))
    return out


def hs_parse_memdiag(events):
    """MemoryDiagnostics-Results: 1201 = finished without errors, 1101 = errors found. Returns newest or None."""
    best = None
    for e in events:
        if e.get("id") in (1101, 1201) and e.get("t") and (best is None or e["t"] > best["t"]):
            best = {"t": e["t"], "errors": e["id"] == 1101, "text": e.get("text") or ""}
    return best


def hs_parse_battery_xml(text):
    """powercfg /batteryreport /xml -> [{design, full, cycles, health_pct}] (mWh)."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(re.sub(r"^\ufeff", "", str(text or "")).strip())
    except ET.ParseError:
        return []
    tag = lambda e: e.tag.rsplit("}", 1)[-1]
    out = []
    for b in (e for e in root.iter() if tag(e) == "Battery"):
        f = dict((tag(c), (c.text or "").strip()) for c in b)
        dc, fcc = safe_int(f.get("DesignCapacity"), 0) or 0, safe_int(f.get("FullChargeCapacity"), 0) or 0
        if not dc:
            continue
        out.append({"design": dc, "full": fcc, "cycles": safe_int(f.get("CycleCount"), 0) or None,
                    "health_pct": round(100.0 * fcc / dc, 1)})
    return out


def hs_parse_disk_json(obj):
    """Output of the one-call Get-StorageReliabilityCounter script -> [{id, name, bus, media, health, temp_c, wear_pct,
    read_errors, write_errors, hours, letters}]."""
    obj = obj if isinstance(obj, dict) else {}
    lst = lambda x: [i for i in (x if isinstance(x, list) else ([x] if x else [])) if isinstance(i, dict)]
    rc = dict((str(r.get("id")), r) for r in lst(obj.get("rc")))
    letters = {}
    for p in lst(obj.get("part")):
        letters.setdefault(str(p.get("disk")), []).append(str(p.get("l")).upper())
    out = []
    for d in lst(obj.get("pd")):
        r = rc.get(str(d.get("id")), {})
        out.append({"id": str(d.get("id")), "name": d.get("name") or "", "bus": d.get("bus") or None,
                    "media": d.get("media") or None, "health": d.get("health") or None,
                    "temp_c": safe_int(r.get("temp")) or None, "wear_pct": safe_int(r.get("wear")),
                    "read_errors": safe_int(r.get("rerr")), "write_errors": safe_int(r.get("werr")),
                    "hours": safe_int(r.get("hours")), "has_counters": bool(r),
                    "letters": sorted(letters.get(str(d.get("id")), []))})
    return out


# ---------------------------------------------------------------------------
# Check builders
# ---------------------------------------------------------------------------

def _hs_chk(cid, name_l, status, value=None, expected=None, evidence=None, fix=None, source="", w=1.0):
    return {"id": cid, "name": name_l, "status": status, "value": value, "expected": expected,
            "evidence": evidence or "", "fix": fix, "source": source, "weight": w}


def _hs_unknown(cid, name_l, why_l, expected=None, fix=None, source=""):
    return _hs_chk(cid, name_l, "unknown", None, expected, why_l["pt"] if isinstance(why_l, dict) else why_l, fix, source)


def _hs_sev(n, warn_at, bad_at):
    return "bad" if n >= bad_at else ("warn" if n >= warn_at else "ok")


def _hs_ids(sig):
    return dict((str(k), safe_int(v, 0) or 0) for k, v in ((sig or {}).get("ids") or {}).items())


def _hs_n(raw, key):
    ev = raw.get("events") or {}
    s = ev.get(key)
    return (safe_int(s.get("n"), 0) or 0) if isinstance(s, dict) else 0


def _hs_ev_ok(raw):
    ev = raw.get("events")
    return isinstance(ev, dict) and ev.get("ok") is not False and "whea" in ev


_FIX_EVLOG = L("The Windows event logs could not be read. Run VOLT as administrator and scan again.",
               "Não foi possível ler os logs de eventos do Windows. Abra o VOLT como administrador e rode a varredura de novo.")


def _hs_ev_unknown(cid, name_l, src):
    return _hs_unknown(cid, name_l, L("Event log not readable.", "Log de eventos não legível."), None,
                       {"en": _FIX_EVLOG["en"], "pt": _FIX_EVLOG["pt"]}, src)


def _hs_cpu(raw):
    out = []
    n_cpu = L("Machine-check errors (WHEA)", "Erros de hardware da CPU (WHEA)")
    if _hs_ev_ok(raw):
        ids = _hs_ids(raw["events"]["whea"])
        fatal, corr = ids.get("18", 0), ids.get("19", 0)
        st = "bad" if fatal else ("warn" if corr else "ok")
        out.append(_hs_chk("cpu_whea", n_cpu, st, "%d fatal, %d corrigidos" % (fatal, corr), "0",
                           "WHEA-Logger 18/19, %d dias: %d fatal(is), %d corrigido(s)." % (raw.get("days", HS_DAYS), fatal, corr),
                           None if st == "ok" else L(
                               "Undo any undervolt or CPU overclock, update the BIOS, and watch the temperatures. If fatal errors continue, the processor or its power delivery may be failing: back up and contact HP support.",
                               "Desfaça qualquer undervolt ou overclock da CPU, atualize a BIOS e acompanhe as temperaturas. Se os erros fatais continuarem, o processador ou a alimentação dele pode estar falhando: faça backup e procure o suporte da HP."),
                           "Microsoft-Windows-WHEA-Logger"))
        n37 = _hs_n(raw, "cpu_limit")
        st = "ok" if n37 == 0 else ("warn" if n37 <= 200 else "bad")
        out.append(_hs_chk("cpu_throttle", L("Throttling by firmware/thermal", "Redução de velocidade (throttling)"), st,
                           "%d eventos" % n37, "0",
                           "Kernel-Processor-Power 37 em %d dias: %d. Cada evento é a CPU rodando abaixo da frequência por limite de temperatura ou energia." % (raw.get("days", HS_DAYS), n37),
                           None if st == "ok" else L(
                               "Clean the fans and vents, use a hard surface or a cooling base, and in OMEN Gaming Hub pick Performance mode while plugged in. Fewer than a few events per week is normal on a laptop.",
                               "Limpe as ventoinhas e saídas de ar, use uma superfície firme ou base de resfriamento e, no OMEN Gaming Hub, escolha o modo Desempenho com o carregador ligado. Poucos eventos por semana é normal em notebook."),
                           "Microsoft-Windows-Kernel-Processor-Power"))
    else:
        out.append(_hs_ev_unknown("cpu_whea", n_cpu, "WHEA-Logger"))
        out.append(_hs_ev_unknown("cpu_throttle", L("Throttling by firmware/thermal", "Redução de velocidade (throttling)"),
                                  "Kernel-Processor-Power"))
    return out


def _hs_temp_check(cid, name_l, temp, warn, bad, what, fix_l, source):
    if temp is None:
        return _hs_unknown(cid, name_l, L("No temperature reading yet.", "Ainda sem leitura de temperatura."),
                           "< %d °C" % warn,
                           L("Play for a while with the overlay or a session recording on, then scan again. HWiNFO running in sensors mode also works.",
                             "Jogue um pouco com o overlay ou uma gravação de sessão ligados e rode a varredura de novo. O HWiNFO em modo sensores também serve."), source)
    st = "bad" if temp >= bad else ("warn" if temp >= warn else "ok")
    return _hs_chk(cid, name_l, st, "%d °C" % round(temp), "< %d °C" % warn,
                   "%s: %d °C (%s)." % (what, round(temp), source), None if st == "ok" else fix_l, source)


def _hs_thermal(raw):
    t = raw.get("temps") or {}
    out = []
    out.append(_hs_temp_check("cpu_temp_max", L("CPU peak temperature", "Pico de temperatura da CPU"), t.get("cpu_max"), 90, 98,
                              "Maior temperatura da CPU registrada", L(
                                  "Clean the vents and fans, replace dried thermal paste if the laptop is old, and avoid soft surfaces. Sustained 90 °C or more shortens the life of the chip.",
                                  "Limpe as saídas de ar e ventoinhas, troque a pasta térmica se o notebook for antigo e evite superfícies macias. Passar de 90 °C por muito tempo reduz a vida útil do chip."),
                              t.get("cpu_src") or "sensors"))
    out.append(_hs_temp_check("gpu_temp_max", L("GPU peak temperature", "Pico de temperatura da GPU"), t.get("gpu_max"), 83, 90,
                              "Maior temperatura da GPU registrada", L(
                                  "Lift the back of the laptop for airflow, clean the vents and consider a lower power or frame limit for long sessions.",
                                  "Eleve a parte de trás do notebook para circular ar, limpe as saídas de ar e considere limitar a potência ou os FPS em sessões longas."),
                              t.get("gpu_src") or "nvidia-smi"))
    return out


def _hs_gpu(raw):
    out = []
    ev_ok = _hs_ev_ok(raw)
    nm = L("GPU driver crashes (nvlddmkm)", "Travamentos do driver da GPU (nvlddmkm)")
    if ev_ok:
        ids = _hs_ids(raw["events"].get("nvlddmkm"))
        n = _hs_n(raw, "nvlddmkm")
        det = ", ".join("id %s x%d" % kv for kv in sorted(ids.items())) or "nenhum"
        st = _hs_sev(n, 1, 6)
        out.append(_hs_chk("gpu_nvlddmkm", nm, st, "%d eventos" % n, "0",
                           "nvlddmkm (ids 13/14/153) em %d dias: %d (%s)." % (raw.get("days", HS_DAYS), n, det),
                           None if st == "ok" else L(
                               "Do a clean install of the NVIDIA driver (use DDU in safe mode), undo any GPU overclock or undervolt, and check the GPU temperature. If it keeps happening, test with a different driver version.",
                               "Faça uma instalação limpa do driver da NVIDIA (use o DDU em modo de segurança), desfaça qualquer overclock ou undervolt da GPU e confira a temperatura. Se continuar, teste com outra versão do driver."),
                           "nvlddmkm"))
        t = _hs_n(raw, "tdr")
        st = _hs_sev(t, 1, 5)
        out.append(_hs_chk("gpu_tdr", L("Display driver resets (TDR)", "Reinícios do driver de vídeo (TDR)"), st, "%d eventos" % t, "0",
                           "Display 4101 em %d dias: %d. O Windows reiniciou o driver de vídeo porque a GPU parou de responder." % (raw.get("days", HS_DAYS), t),
                           None if st == "ok" else L(
                               "Same steps as above. Also close overlays and capture tools one at a time to find which one triggers it, and keep the GPU cool.",
                               "Mesmos passos acima. Feche também overlays e programas de captura, um de cada vez, para descobrir qual provoca o problema, e mantenha a GPU fria."),
                           "Display 4101"))
        p = sum(v for k, v in _hs_ids(raw["events"].get("whea")).items() if k in ("17", "20"))
        out.append(_hs_chk("gpu_pcie", L("PCIe bus errors", "Erros no barramento PCIe"), "ok" if not p else ("warn" if p < 10 else "bad"),
                           "%d eventos" % p, "0", "WHEA-Logger 17/20 (PCI Express) em %d dias: %d." % (raw.get("days", HS_DAYS), p),
                           None if not p else L(
                               "Update the BIOS and chipset drivers. Frequent PCIe errors on a laptop point to the GPU board or its connection: contact support.",
                               "Atualize a BIOS e os drivers de chipset. Muitos erros de PCIe em notebook apontam para a placa da GPU ou sua conexão: procure o suporte."),
                           "Microsoft-Windows-WHEA-Logger"))
    else:
        out.append(_hs_ev_unknown("gpu_nvlddmkm", nm, "nvlddmkm"))
        out.append(_hs_ev_unknown("gpu_tdr", L("Display driver resets (TDR)", "Reinícios do driver de vídeo (TDR)"), "Display 4101"))
    dn = L("NVIDIA driver version", "Versão do driver da NVIDIA")
    ev = raw.get("nv_eval")
    if isinstance(ev, dict) and ev.get("sev") not in (None, "unknown"):
        sev = {"major": "bad", "critical": "bad", "minor": "warn"}.get(ev.get("sev"), "ok")
        age = ev.get("age_days")
        evid = "Driver %s (ramo %s), segurança: %s%s. Mais recente conhecido: %s." % (
            ev.get("version"), ev.get("branch"), ev.get("patched"), ", %d dias de idade" % age if age is not None else "", ev.get("latest"))
        out.append(_hs_chk("gpu_driver", dn, sev, ev.get("version"), ">= %s" % ev.get("latest"), evid,
                           None if sev == "ok" else L(
                               "Download the current Game Ready or Studio driver from nvidia.com and choose a clean installation.",
                               "Baixe o driver Game Ready ou Studio mais recente em nvidia.com e escolha a instalação limpa."),
                           "health_nv_driver_eval"))
    else:
        out.append(_hs_unknown("gpu_driver", dn, L("Driver version not readable.", "Versão do driver não legível."), None,
                               L("Check that the NVIDIA driver is installed (nvidia-smi should run).",
                                 "Confirme que o driver da NVIDIA está instalado (o nvidia-smi deve funcionar)."), "nvidia-smi"))
    return out


def _hs_ram(raw):
    out = []
    nm = L("Memory hardware errors (WHEA)", "Erros de hardware da memória (WHEA)")
    if _hs_ev_ok(raw):
        ids = _hs_ids(raw["events"]["whea"])
        n = ids.get("47", 0)
        st = _hs_sev(n, 1, 10)
        out.append(_hs_chk("ram_whea", nm, st, "%d eventos" % n, "0",
                           "WHEA-Logger 47 (memória corrigida) em %d dias: %d." % (raw.get("days", HS_DAYS), n),
                           None if st == "ok" else L(
                               "Reseat the memory modules, run the Windows Memory Diagnostic (mdsched) and, if errors persist, replace the faulty module.",
                               "Reencaixe os pentes de memória, rode o Diagnóstico de Memória do Windows (mdsched) e, se os erros persistirem, troque o pente com defeito."),
                           "Microsoft-Windows-WHEA-Logger"))
    else:
        out.append(_hs_ev_unknown("ram_whea", nm, "WHEA-Logger"))
    md = raw.get("memdiag")
    nm = L("Windows Memory Diagnostic", "Diagnóstico de Memória do Windows")
    mdfix = L("Open Start, type mdsched, choose restart and check now. It takes about 20 minutes for 40 GB and cannot run while you play.",
              "Abra o Iniciar, digite mdsched e escolha reiniciar e verificar agora. Leva uns 20 minutos com 40 GB e não dá para usar o PC durante o teste.")
    if raw.get("memdiag_read") is False:
        out.append(_hs_unknown("ram_memdiag", nm, L("Log not readable.", "Log não legível."), "sem erros", mdfix, "MemoryDiagnostics-Results"))
    elif md is None:
        out.append(_hs_unknown("ram_memdiag", nm, L("The memory test has never been run on this PC.", "O teste de memória nunca foi executado neste PC."),
                               "sem erros", mdfix, "MemoryDiagnostics-Results"))
    else:
        out.append(_hs_chk("ram_memdiag", nm, "bad" if md["errors"] else "ok", "erros encontrados" if md["errors"] else "sem erros",
                           "sem erros", "Último resultado em %s: %s." % (str(md["t"])[:10], "ERROS detectados" if md["errors"] else "nenhum erro"),
                           mdfix if md["errors"] else None, "MemoryDiagnostics-Results"))
    mods = [m for m in ((raw.get("hw") or {}).get("ram_modules") or []) if m.get("size_mb")]
    nm = L("Memory module pairing", "Par de pentes de memória")
    if not mods:
        out.append(_hs_unknown("ram_sticks", nm, L("Module list not readable.", "Lista de pentes não legível."), "pentes iguais",
                               None, "Win32_PhysicalMemory"))
    else:
        sizes = [int(m["size_mb"] // 1024) for m in mods]
        speeds = set(m.get("configured") for m in mods if m.get("configured"))
        desc = " + ".join("%d GB" % s for s in sizes)
        mism = len(set(sizes)) > 1 or len(speeds) > 1
        if len(mods) == 1:
            st, why = "warn", "Só um pente: a memória roda em canal único, mais lenta."
        elif mism:
            st, why = "warn", "Pentes de tamanhos diferentes (%s): só a parte emparelhada roda em canal duplo; o resto roda em canal único, o que pode custar FPS em jogos limitados pela CPU." % desc
        else:
            st, why = "ok", "Pentes iguais (%s) em canal duplo." % desc
        out.append(_hs_chk("ram_sticks", nm, st, desc, "pentes iguais", why,
                           None if st == "ok" else L(
                               "It works, but for the best speed use two identical SODIMMs (for example 2 x 16 GB DDR5). Only worth buying if you are upgrading anyway.",
                               "Funciona, mas para a melhor velocidade use dois SODIMM idênticos (por exemplo 2 x 16 GB DDR5). Só vale comprar se for fazer upgrade de qualquer jeito."),
                           "Win32_PhysicalMemory"))
    return out


def _hs_disk(raw):
    out = []
    drives = raw.get("drives") or []
    phys = raw.get("disks") or []
    n_smart = L("Disk health (SMART)", "Saúde do disco (SMART)")
    if not phys and not drives:
        out.append(_hs_unknown("disk_smart", n_smart, L("Disk counters not readable.", "Contadores do disco não legíveis."), "saudável",
                               L("Run VOLT as administrator so Windows lets it read the SSD health counters.",
                                 "Abra o VOLT como administrador para o Windows liberar a leitura dos contadores de saúde do SSD."), "Get-StorageReliabilityCounter"))
    else:
        rows = phys or drives
        worst, parts, vals = "ok", [], []
        for d in rows:
            wear = d.get("wear_pct")
            health = d.get("health")
            re_, we_ = d.get("read_errors") or 0, d.get("write_errors") or 0
            has = d.get("has_counters", d.get("smart_source") is not None)
            st = "ok"
            if (health and health != "Healthy") or re_ or we_ or (d.get("media_errors") or 0) or (wear is not None and wear >= 90):
                st = "bad"
            elif wear is not None and wear >= 70:
                st = "warn"
            elif wear is None or not has:
                st = "unknown"
            name = d.get("name") or d.get("model") or "disco"
            parts.append("%s: %s, desgaste %s, erros de leitura %s" % (name, health or "?", "%d%%" % wear if wear is not None else "?", re_ if has else "?"))
            vals.append("%s %s" % (name, "%d%%" % wear if wear is not None else "?"))
            rank = {"ok": 0, "unknown": 1, "warn": 2, "bad": 3}
            if rank[st] > rank[worst]:
                worst = st
        out.append(_hs_chk("disk_smart", n_smart, worst, "; ".join(vals), "desgaste < 70 %, 0 erros", " | ".join(parts) + ".",
                           None if worst == "ok" else (L(
                               "Back up your important files now and replace the SSD soon. Check the vendor tool (for example KIOXIA SSD Utility) for details.",
                               "Faça backup dos arquivos importantes agora e planeje trocar o SSD. Veja a ferramenta do fabricante (por exemplo KIOXIA SSD Utility) para detalhes.") if worst in ("bad", "warn") else L(
                               "Run VOLT as administrator so the wear and error counters can be read.",
                               "Abra o VOLT como administrador para conseguir ler os contadores de desgaste e erros.")),
                           "Get-StorageReliabilityCounter", w=2.0))
        temps = [d.get("temp_c") for d in rows if d.get("temp_c")]
        if temps:
            t = max(temps)
            st = "bad" if t >= 75 else ("warn" if t >= 65 else "ok")
            out.append(_hs_chk("disk_temp", L("Disk temperature", "Temperatura do disco"), st, "%d °C" % t, "< 65 °C", "Maior temperatura de disco lida: %d °C." % t,
                               None if st == "ok" else L("Improve airflow and avoid long heavy writes. NVMe SSDs throttle around 80 °C.",
                                                         "Melhore a circulação de ar e evite escritas pesadas e longas. SSDs NVMe reduzem a velocidade perto de 80 °C."),
                               "Get-StorageReliabilityCounter"))
    if _hs_ev_ok(raw):
        n = _hs_n(raw, "disk") + _hs_n(raw, "ntfs") + _hs_n(raw, "nvme")
        ids = {}
        for k in ("disk", "ntfs", "nvme"):
            for i, c in _hs_ids(raw["events"].get(k)).items():
                ids[i] = ids.get(i, 0) + c
        serious = ids.get("7", 0) + ids.get("55", 0) + ids.get("98", 0)
        st = "ok" if n == 0 else ("bad" if (serious or n >= 5) else "warn")
        out.append(_hs_chk("disk_events", L("Disk and file system errors", "Erros de disco e sistema de arquivos"), st, "%d eventos" % n, "0",
                           "disk 7/11/51/153, Ntfs 55/98, stornvme em %d dias: %d (%s)." % (raw.get("days", HS_DAYS), n, ", ".join("id %s x%d" % kv for kv in sorted(ids.items())) or "nenhum"),
                           None if st == "ok" else L(
                               "Back up first. Then run chkdsk /scan in a terminal as administrator and check the SSD health with the vendor tool.",
                               "Faça backup primeiro. Depois rode chkdsk /scan em um terminal como administrador e confira a saúde do SSD com a ferramenta do fabricante."),
                           "disk / Ntfs / stornvme", w=2.0))
    else:
        out.append(_hs_ev_unknown("disk_events", L("Disk and file system errors", "Erros de disco e sistema de arquivos"), "disk / Ntfs"))
    sysd = [d for d in drives if d.get("system")] or drives[:1]
    nm = L("Free space on the system drive", "Espaço livre no disco do sistema")
    if sysd and sysd[0].get("total"):
        d = sysd[0]
        pct = 100.0 * d["free"] / d["total"]
        st = "bad" if pct < 10 else ("warn" if pct < 20 else "ok")
        out.append(_hs_chk("disk_free", nm, st, "%.1f %% livre (%s)" % (pct, fmt_bytes(d["free"])), ">= 20 %",
                           "Unidade %s: %s livres de %s." % (d.get("letter"), fmt_bytes(d["free"]), fmt_bytes(d["total"])),
                           None if st == "ok" else L(
                               "Free up space: run the VOLT cleaner, uninstall games you do not play and move large files to another drive. An SSD with less than 10% free gets slower and wears faster.",
                               "Libere espaço: rode o limpador do VOLT, desinstale jogos que você não joga e mova arquivos grandes para outro disco. SSD com menos de 10% livre fica mais lento e se desgasta mais rápido."),
                           "disk_usage", w=1.5))
    else:
        out.append(_hs_unknown("disk_free", nm, L("Drive size not readable.", "Tamanho do disco não legível."), ">= 20 %", None, "disk_usage"))
    return out


def _hs_battery(raw):
    b = raw.get("battery") or []
    if not b:
        return []
    b = b[0]
    out = []
    h = b.get("health_pct")
    st = "unknown" if h is None else ("bad" if h < 60 else ("warn" if h < 80 else "ok"))
    out.append(_hs_chk("battery_health", L("Battery capacity (wear)", "Capacidade da bateria (desgaste)"), st,
                       "%.0f %%" % h if h is not None else None, ">= 80 %",
                       "Capacidade de projeto %s mWh, carga máxima atual %s mWh." % (b.get("design"), b.get("full")),
                       None if st in ("ok",) else L(
                           "The battery holds noticeably less than new. For daily use plugged in, set the HP battery care limit (80 %) in the BIOS or Hub; replace the battery if you need long unplugged time.",
                           "A bateria guarda bem menos que nova. Se usa quase sempre na tomada, ative o limite de carga de 80 % da HP na BIOS ou no Hub; troque a bateria se precisar de muito tempo sem tomada."),
                       "powercfg /batteryreport"))
    c = b.get("cycles")
    if c is None:
        out.append(_hs_unknown("battery_cycles", L("Charge cycles", "Ciclos de carga"), L("Cycle count not reported by this battery.", "Esta bateria não informa a contagem de ciclos."), "< 800", None, "powercfg /batteryreport"))
    else:
        st = "bad" if c >= 1200 else ("warn" if c >= 800 else "ok")
        out.append(_hs_chk("battery_cycles", L("Charge cycles", "Ciclos de carga"), st, "%d ciclos" % c, "< 800", "Contagem de ciclos: %d." % c,
                           None if st == "ok" else L("Most laptop batteries are rated for 500 to 1000 cycles. Plan a replacement.",
                                                     "A maioria das baterias de notebook é projetada para 500 a 1000 ciclos. Planeje a troca."),
                           "powercfg /batteryreport"))
    return out


def _hs_system(raw):
    out = []
    if _hs_ev_ok(raw):
        ev = raw["events"]
        days = raw.get("days", HS_DAYS)
        evs = [e for e in ((ev.get("kp41") or {}).get("events") or []) if isinstance(e, dict)]
        n_all = _hs_n(raw, "kp41")
        forced = len([e for e in evs if e.get("forced_off")])
        coded = [e for e in evs if e.get("bugcheck")]
        unexpl = max(0, n_all - forced)
        st = "bad" if (coded or unexpl >= 3) else ("warn" if unexpl else "ok")
        out.append(_hs_chk("sys_kp41", L("Unexpected restarts (Kernel-Power 41)", "Reinícios inesperados (Kernel-Power 41)"), st,
                           "%d (%d sem causa)" % (n_all, unexpl), "0",
                           "Kernel-Power 41 em %d dias: %d total, %d por botão de energia, %d sem causa identificada%s." % (
                               days, n_all, forced, unexpl, "; códigos " + ", ".join(e["bugcheck_hex"] for e in coded if e.get("bugcheck_hex")) if coded else ""),
                           None if st == "ok" else L(
                               "The PC lost power or froze and restarted. Check the charger and power cable, update the BIOS and GPU driver, and watch temperatures. If it repeats during games, lower the GPU power limit as a test.",
                               "O PC perdeu energia ou travou e reiniciou. Confira o carregador e o cabo, atualize a BIOS e o driver da GPU e acompanhe as temperaturas. Se repetir em jogos, teste reduzindo o limite de potência da GPU."),
                           "Kernel-Power 41", w=2.0))
        b = _hs_n(raw, "bugcheck")
        st = _hs_sev(b, 1, 3)
        out.append(_hs_chk("sys_bugcheck", L("Blue screens (BugCheck 1001)", "Telas azuis (BugCheck 1001)"), st, "%d" % b, "0",
                           "WER-SystemErrorReporting 1001 em %d dias: %d." % (days, b),
                           None if st == "ok" else L(
                               "Note the stop code (0x116 = GPU driver, 0x124 = hardware, 0x133 = DPC watchdog), update drivers and the BIOS, and run the memory test.",
                               "Anote o código de parada (0x116 = driver de vídeo, 0x124 = hardware, 0x133 = DPC watchdog), atualize drivers e BIOS e rode o teste de memória."),
                           "WER-SystemErrorReporting 1001", w=2.0))
    else:
        out.append(_hs_ev_unknown("sys_kp41", L("Unexpected restarts (Kernel-Power 41)", "Reinícios inesperados (Kernel-Power 41)"), "Kernel-Power"))
        out.append(_hs_ev_unknown("sys_bugcheck", L("Blue screens (BugCheck 1001)", "Telas azuis (BugCheck 1001)"), "BugCheck"))
    crashes = raw.get("crashes")
    ng, no = L("Game crashes", "Travamentos de jogos"), L("Other app crashes", "Travamentos de outros programas")
    if crashes is None:
        out.append(_hs_ev_unknown("sys_crash_games", ng, "Application Error"))
        out.append(_hs_ev_unknown("sys_crash_apps", no, "Application Error"))
    else:
        days = raw.get("days", HS_DAYS)
        g = [c for c in crashes if c.get("game")]
        o = [c for c in crashes if not c.get("game")]
        gn = sum(c["n"] for c in g)
        gmax = max([c["n"] for c in g] or [0])
        st = "bad" if gmax >= 10 else ("warn" if gmax >= 3 else "ok")
        out.append(_hs_chk("sys_crash_games", ng, st, "%d" % gn, "< 3 por jogo",
                           "Application Error 1000 / Hang 1002 em %d dias: %s." % (days, ", ".join("%s x%d" % (c["exe"], c["n"]) for c in g[:6]) or "nenhum travamento de jogo"),
                           None if st == "ok" else L(
                               "Verify the game files in the launcher, update the GPU driver, and disable overlays and capture tools for that game. Crashes that repeat after a clean driver install point to RAM, GPU or temperature.",
                               "Verifique os arquivos do jogo no launcher, atualize o driver da GPU e desligue overlays e programas de captura nesse jogo. Se continuar depois de uma instalação limpa do driver, suspeite de RAM, GPU ou temperatura."),
                           "Application Error 1000/1002", w=1.5))
        omax = max([c["n"] for c in o] or [0])
        st = "bad" if omax >= 20 else ("warn" if omax >= 5 else "ok")
        out.append(_hs_chk("sys_crash_apps", no, st, "%d" % sum(c["n"] for c in o), "< 5 por programa",
                           "Em %d dias: %s." % (days, ", ".join("%s x%d" % (c["exe"], c["n"]) for c in o[:6]) or "nenhum"),
                           None if st == "ok" else L("Update or reinstall the program that keeps crashing.",
                                                     "Atualize ou reinstale o programa que fica travando."), "Application Error 1000/1002"))
    return out


def _hs_drivers(raw):
    out = []
    gpus = (raw.get("hw") or {}).get("gpus") or []
    nm = L("Driver age", "Idade dos drivers")
    old = []
    for g in gpus:
        dd = g.get("driver_date")
        age = _h_days_since(dd, None) if dd else None
        if age is not None and age > 730:
            old.append("%s (%d dias)" % (g.get("name"), age))
    if not gpus:
        out.append(_hs_unknown("drv_age", nm, L("Adapter list not readable.", "Lista de adaptadores não legível."), "< 2 anos", None, "Win32_VideoController"))
    else:
        out.append(_hs_chk("drv_age", nm, "warn" if old else "ok", "%d antigo(s)" % len(old) if old else "em dia", "< 2 anos",
                           ("Drivers de vídeo com mais de 2 anos: %s." % ", ".join(old)) if old else "Drivers de vídeo com menos de 2 anos: " + ", ".join("%s %s" % (g.get("name"), g.get("driver_date") or "?") for g in gpus) + ".",
                           L("Update the Intel graphics driver through Intel Driver & Support Assistant or HP Support Assistant.",
                             "Atualize o driver gráfico da Intel pelo Intel Driver & Support Assistant ou pelo HP Support Assistant.") if old else None,
                           "Win32_VideoController"))
    nm = L("Devices with driver errors", "Dispositivos com erro de driver")
    pnp = raw.get("pnp_problems")
    if pnp is None:
        out.append(_hs_unknown("drv_problem", nm, L("Device list not readable.", "Lista de dispositivos não legível."), "0", None, "Win32_PnPEntity"))
    else:
        st = "ok" if not pnp else ("bad" if any(re.search(r"(?i)display|disk|scsi|net", str(p.get("class"))) for p in pnp) else "warn")
        out.append(_hs_chk("drv_problem", nm, st, "%d" % len(pnp), "0",
                           "Gerenciador de Dispositivos com erro (ConfigManagerErrorCode): %s." % (", ".join("%s (código %s)" % (p.get("name"), p.get("code")) for p in pnp[:5]) or "nenhum"),
                           None if st == "ok" else L("Open Device Manager, right-click the device with the yellow mark and choose Update driver, or reinstall it from the HP support page.",
                                                     "Abra o Gerenciador de Dispositivos, clique com o botão direito no item com a marca amarela e escolha Atualizar driver, ou reinstale pelo site de suporte da HP."),
                           "Win32_PnPEntity"))
    return out


def _hs_display(raw):
    ds = raw.get("displays")
    nm = L("Refresh rate in use", "Taxa de atualização em uso")
    if not ds:
        return [_hs_unknown("disp_refresh", nm, L("Display list not readable.", "Lista de telas não legível."), "máxima da tela", None, "EnumDisplaySettings")]
    prim = [d for d in ds if d.get("primary")] or ds[:1]
    p = prim[0]
    hz, mx = p.get("hz"), p.get("max_hz")
    ok = bool(hz and mx and hz >= mx - 1)
    return [_hs_chk("disp_refresh", nm, "ok" if ok else "warn", "%s Hz" % hz, ">= %s Hz" % mx,
                    "Tela principal %s: %s Hz em uso, máximo do painel %s Hz. %d tela(s) ativa(s)." % (p.get("name"), hz, mx, len(ds)),
                    None if ok else L("Open Settings > System > Display > Advanced display and choose the highest refresh rate. Also check the cable or USB-C port supports it.",
                                      "Abra Configurações > Sistema > Vídeo > Vídeo avançado e escolha a maior taxa de atualização. Confira também se o cabo ou a porta USB-C suporta."),
                    "EnumDisplaySettings")]


_HS_BUILDERS = {"cpu": lambda r: _hs_cpu(r), "gpu": _hs_gpu, "ram": _hs_ram, "disk": _hs_disk, "battery": _hs_battery,
                "thermal": _hs_thermal, "system": _hs_system, "drivers": _hs_drivers, "display": _hs_display}


# ---------------------------------------------------------------------------
# Scoring and assembly
# ---------------------------------------------------------------------------

def hs_component_status(checks):
    sts = [c["status"] for c in checks]
    if "bad" in sts:
        return "bad"
    if "warn" in sts:
        return "warn"
    if not sts or all(s == "unknown" for s in sts):
        return "unknown"
    if sts.count("unknown") * 2 >= len(sts):
        return "unknown"
    return "ok"


def hs_component_score(checks):
    tw = sum(c.get("weight", 1.0) for c in checks)
    return sum(HS_POINTS[c["status"]] * c.get("weight", 1.0) for c in checks) / tw if tw else None


def hs_score(components):
    """0..100. Weighted mean over the components present; unknown = 50 points (never 100); any bad check caps at 80,
    any unknown caps at 95."""
    num = den = 0.0
    for c in components:
        s = hs_component_score(c["checks"])
        if s is None:
            continue
        w = HS_WEIGHTS.get(c["id"], 5)
        num += s * w
        den += w
    if not den:
        return 0
    score = num / den
    sts = [k["status"] for c in components for k in c["checks"]]
    if "bad" in sts:
        score = min(score, 80.0)
    if "unknown" in sts:
        score = min(score, 95.0)
    return int(round(clamp(score, 0, 100)))


def _hs_summary(cid, checks, st):
    bad = [c for c in checks if c["status"] == "bad"]
    warn = [c for c in checks if c["status"] == "warn"]
    unk = [c for c in checks if c["status"] == "unknown"]
    nm = HS_COMP_NAMES[cid]
    if st == "ok":
        n = len(checks)
        en = ("The only check passed." if n == 1 else "All %d checks passed." % n)
        pt = ("A única verificação passou." if n == 1 else "As %d verificações passaram." % n)
        if unk:
            en += " (%d could not be read)" % len(unk)
            pt += (" (1 não pôde ser lida)" if len(unk) == 1 else " (%d não puderam ser lidas)" % len(unk))
        return L(en, pt)
    if st == "unknown":
        return L("Could not be checked: %d of %d readings are missing." % (len(unk), len(checks)),
                 "Não deu para verificar: faltam %d de %d leituras." % (len(unk), len(checks)))
    names = [c["name"] for c in (bad or warn)]
    n = len(bad) + len(warn)
    lst_en = ", ".join(x["en"] for x in names[:3])
    lst_pt = ", ".join(x["pt"] for x in names[:3])
    return L(("1 issue: %s." % lst_en) if n == 1 else ("%d issues: %s." % (n, lst_en)),
             ("1 ponto de atenção: %s." % lst_pt) if n == 1 else ("%d pontos de atenção: %s." % (n, lst_pt)))


def hs_evaluate(raw):
    """Pure: raw collected facts -> {components, score}. Components with no applicable hardware (battery on a desktop)
    are left out."""
    comps = []
    for cid in HS_ORDER:
        try:
            checks = _HS_BUILDERS[cid](raw)
        except Exception as e:
            log_exc("healthscan %s" % cid)
            checks = [_hs_unknown(cid + "_error", HS_COMP_NAMES[cid], L("Check failed: %s" % e, "A verificação falhou: %s" % e))]
        if not checks:
            continue
        st = hs_component_status(checks)
        pub = [dict((k, v) for k, v in c.items() if k != "weight") for c in checks]
        comps.append({"id": cid, "name": HS_COMP_NAMES[cid], "status": st, "summary": _hs_summary(cid, checks, st),
                      "checks": pub, "_w": checks})
    score = hs_score([{"id": c["id"], "checks": c["_w"]} for c in comps])
    for c in comps:
        del c["_w"]
    return {"score": score, "components": comps}


# ---------------------------------------------------------------------------
# Collection (live Windows) and demo data
# ---------------------------------------------------------------------------

_HS_PNP_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$p = @(Get-CimInstance Win32_PnPEntity | Where-Object { $_.ConfigManagerErrorCode -ne 0 -and $_.ConfigManagerErrorCode -ne 22 } |
  Select-Object -First 20 | ForEach-Object { [ordered]@{ name = "$($_.Name)"; code = [int]$_.ConfigManagerErrorCode; class = "$($_.PNPClass)" } })
ConvertTo-Json -Compress -Depth 3 -InputObject $p
"""

_HS_DEMO = {
    "days": 30,
    "events": {"ok": True, "days": 30, "total": 4,
               "whea": {"n": 0, "last": None, "ids": {}, "levels": {}, "fatal": 0, "corrected": 0},
               "kp41": {"n": 1, "last": "2026-12-03T22:14:09.000Z", "ids": {"41": 1}, "levels": {"1": 1},
                        "events": [{"t": "2026-12-03T22:14:09.000Z", "bugcheck": 0, "bugcheck_hex": None, "forced_off": False, "sleep": False}]},
               "dirty_shutdown": {"n": 1, "last": "2026-12-03T22:14:30.000Z", "ids": {"6008": 1}, "levels": {}},
               "bugcheck": {"n": 0, "last": None, "ids": {}, "levels": {}},
               "tdr": {"n": 2, "last": "2026-12-09T21:02:44.000Z", "ids": {"4101": 2}, "levels": {"3": 2}},
               "nvlddmkm": {"n": 2, "last": "2026-12-09T21:02:41.000Z", "ids": {"13": 1, "153": 1}, "levels": {"2": 2}},
               "disk": {"n": 0, "last": None, "ids": {}, "levels": {}}, "nvme": {"n": 0, "last": None, "ids": {}, "levels": {}},
               "ntfs": {"n": 0, "last": None, "ids": {}, "levels": {}},
               "cpu_limit": {"n": 14, "last": "2026-12-18T20:31:02.000Z", "ids": {"37": 14}, "levels": {"3": 14}}},
    "crashes": [{"exe": "msedgewebview2.exe", "n": 2, "crashes": 2, "hangs": 0, "game": False, "last": "2026-12-11T14:02:00.000Z"},
                {"exe": "deadlock.exe", "n": 1, "crashes": 1, "hangs": 0, "game": True, "last": "2026-12-09T21:02:50.000Z"}],
    "memdiag": None, "memdiag_read": True,
    "drives": [{"letter": "C", "mount": "C:\\", "total": 1022779977728, "used": 924547563520, "free": 98232414208, "system": True,
                "model": "KBG50ZNV1T02 KIOXIA", "health": "Healthy", "temp_c": 41, "wear_pct": 6, "smart_source": "storage"}],
    "disks": [{"id": "0", "name": "KBG50ZNV1T02 KIOXIA", "bus": "NVMe", "media": "SSD", "health": "Healthy", "temp_c": 41,
               "wear_pct": 6, "read_errors": 0, "write_errors": 0, "hours": 2910, "has_counters": True, "letters": ["C"]}],
    "battery": [{"design": 83000, "full": 73000, "cycles": 142, "health_pct": 88.0}],
    "hw": {"ram_modules": [{"locator": "DIMM 0", "size_mb": 8192, "configured": 5200, "speed": 5600},
                           {"locator": "DIMM 0", "size_mb": 32768, "configured": 5200, "speed": 5600}],
           "gpus": [{"name": "Intel(R) UHD Graphics", "driver": "32.0.101.6881", "driver_date": "2025-06-10"},
                    {"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "driver": "592.82", "driver_date": "2026-06-02"}]},
    "nv_eval": {"sev": "ok", "version": "592.82", "branch": "R590", "patched": "yes", "latest": "596.21", "age_days": 202},
    "temps": {"cpu_max": 88, "cpu_src": "sessão de jogo", "gpu_max": 79, "gpu_src": "sessão de jogo"},
    "displays": [{"name": "Generic PnP Monitor", "hz": 200, "max_hz": 200, "primary": True},
                 {"name": "Generic PnP Monitor", "hz": 165, "max_hz": 165, "primary": False}],
    "pnp_problems": [],
}


def _hs_session_temps():
    """Highest CPU/GPU temperature in the most recent recorded sessions (reads meta files only)."""
    d = os.path.join(DATA_DIR, "sessions")
    best = {"cpu": None, "gpu": None}
    try:
        files = sorted((f for f in os.listdir(d) if f.endswith(".meta.json")), reverse=True)[:8]
    except OSError:
        return best
    for f in files:
        m = read_json(os.path.join(d, f), None)
        if not isinstance(m, dict):
            continue
        st = m.get("stats") if isinstance(m.get("stats"), dict) else m
        for key, names in (("cpu", ("cpu_temp_max",)), ("gpu", ("gpu_temp_max",))):
            for nme in names:
                v = safe_float(st.get(nme))
                if v and (best[key] is None or v > best[key]):
                    best[key] = v
    return best


def hs_collect(job, deep):
    """Live collection (Windows). Every stage is isolated: a failing stage leaves its keys absent -> unknown checks."""
    t0 = time.time()
    budget = HS_BUDGET_S[bool(deep)]
    raw = {"days": HS_DAYS, "deep": bool(deep), "errors": []}
    wt = 40 if deep else 25

    def left():
        return budget - (time.time() - t0)

    def stage(name, pct, fn):
        if job_cancelled(job):
            raise _HsCancel()
        job_progress(job, pct, L("Reading %s" % name[0], "Lendo %s" % name[1]))
        if left() < 0:
            raw["errors"].append("time budget: skipped %s" % name[0])
            return
        try:
            fn()
        except _HsCancel:
            raise
        except Exception as e:
            raw["errors"].append("%s: %s" % (name[0], e))
            log_exc("healthscan stage %s" % name[0])

    def s_events():
        raw["events"] = event_signals(HS_DAYS)

    def s_apps():
        games = []
        try:
            for g in games_list():
                for x in (g.get("exes") or [g.get("exe")]):
                    if x:
                        games.append(os.path.basename(str(x).replace("\\", "/")))
        except Exception:
            pass
        rc, out, _e = run(["wevtutil", "qe", "Application", "/q:" + hs_xpath((1000, 1002)), "/f:xml", "/c:2000", "/rd:true"], timeout=wt, quiet=True)
        if rc == 0:
            raw["crashes"] = hs_group_crashes(hs_parse_events_xml(out), games)

    def s_memdiag():
        # results live in the System log (provider MemoryDiagnostics-Results); look back a year, tests are rare
        rc, out, _e = run(["wevtutil", "qe", "System", "/q:" + hs_xpath((1101, 1201), 365, "Microsoft-Windows-MemoryDiagnostics-Results"),
                           "/f:xml", "/c:20", "/rd:true"], timeout=wt, quiet=True)
        raw["memdiag"], raw["memdiag_read"] = (hs_parse_memdiag(hs_parse_events_xml(out)), True) if rc == 0 else (None, False)

    def s_disks():
        raw["drives"] = drives_info(force=bool(deep))
        raw["disks"] = hs_parse_disk_json(ps_json(_PB_DISK_PS, timeout=wt) or {})

    def s_battery():
        raw["battery"] = probe_battery_health()

    def s_hw():
        hw = hw_detect() or {}
        raw["hw"] = {"ram_modules": hw.get("ram_modules"), "gpus": hw.get("gpus")}
        ver = hw.get("gpu_driver")
        if ver:
            raw["nv_eval"] = health_nv_driver_eval(ver, inf_date=next((g.get("driver_date") for g in hw.get("gpus") or []
                                                                      if g.get("discrete")), None))
        raw["displays"] = display_paths()

    def s_temps():
        s = sensors_sample() or {}
        ses = _hs_session_temps()
        cpu = [v for v in (ses["cpu"], s.get("cpu_temp")) if v]
        gpu = [v for v in (ses["gpu"], s.get("gpu_temp")) if v]
        raw["temps"] = {"cpu_max": max(cpu) if cpu else None, "gpu_max": max(gpu) if gpu else None,
                        "cpu_src": "sessão/sensores", "gpu_src": "sessão/nvidia-smi"}

    def s_pnp():
        o = ps_json(_HS_PNP_PS, timeout=wt)
        if isinstance(o, dict):
            o = [o]
        if isinstance(o, list):
            raw["pnp_problems"] = [x for x in o if isinstance(x, dict)]

    stage(("events", "eventos"), 5, s_events)
    stage(("app crashes", "travamentos de programas"), 25, s_apps)
    if deep:
        stage(("memory diagnostic", "diagnóstico de memória"), 38, s_memdiag)
    stage(("disks", "discos"), 48, s_disks)
    stage(("battery", "bateria"), 62, s_battery)
    stage(("hardware", "hardware"), 72, s_hw)
    stage(("temperatures", "temperaturas"), 84, s_temps)
    stage(("devices", "dispositivos"), 90, s_pnp)
    return raw


# ---------------------------------------------------------------------------
# Run, persistence, routes
# ---------------------------------------------------------------------------

def _hs_save(res):
    d = _hs_dir()
    os.makedirs(d, exist_ok=True)
    with _HS_LOCK:
        write_json(os.path.join(d, "last.json"), res)
        hist = read_json(os.path.join(d, "history.json"), [])
        hist = hist if isinstance(hist, list) else []
        hist.append({"when": res["when"], "seconds": res["seconds"], "score": res["score"], "deep": res.get("deep", False),
                     "status": dict((c["id"], c["status"]) for c in res["components"])})
        write_json(os.path.join(d, "history.json"), hist[-10:])


def hs_run(job, deep=False):
    """Job body. Read-only. Returns the full result (also persisted)."""
    try:
        return _hs_run(job, deep)
    except _HsCancel:
        return None                       # the job runner marks it cancelled (flag is set); nothing is saved


def _hs_run(job, deep):
    t0 = time.time()
    if DEMO or not IS_WIN:
        for i, cid in enumerate(HS_ORDER):
            if job_cancelled(job):
                raise _HsCancel()
            job_progress(job, 8 + i * 10, L("Checking %s" % HS_COMP_NAMES[cid]["en"], "Verificando %s" % HS_COMP_NAMES[cid]["pt"]))
            time.sleep(0.12)
        raw = copy.deepcopy(_HS_DEMO)
    else:
        raw = hs_collect(job, deep)
    job_progress(job, 95, L("Scoring", "Calculando a nota"))
    res = hs_evaluate(raw)
    res.update({"when": now_iso(), "seconds": round(time.time() - t0, 1), "deep": bool(deep), "demo": bool(DEMO or not IS_WIN),
                "days": raw.get("days", HS_DAYS), "read_errors": raw.get("errors", [])})
    ordered = {"when": res["when"], "seconds": res["seconds"], "score": res["score"]}
    ordered.update(res)
    if job_cancelled(job):
        raise _HsCancel()
    _hs_save(ordered)
    emit("healthscan", {"when": ordered["when"], "score": ordered["score"]})
    return ordered


@route("POST", "/api/healthscan/run")
def api_healthscan_run(req):
    b = getattr(req, "body", None)
    deep = bool(b.get("deep")) if isinstance(b, dict) else False
    return job_submit("healthscan", L("Component health scan (deep)", "Varredura de saúde dos componentes (completa)") if deep
                      else L("Component health scan", "Varredura de saúde dos componentes"), hs_run, deep)


@route("GET", "/api/healthscan/last")
def api_healthscan_last(req):
    r = read_json(os.path.join(_hs_dir(), "last.json"), None)
    if isinstance(r, dict) and r.get("components"):
        return r
    return {"when": None, "seconds": 0, "score": None, "components": [], "empty": True}


@route("GET", "/api/healthscan/history")
def api_healthscan_history(req):
    h = read_json(os.path.join(_hs_dir(), "history.json"), [])
    return {"items": list(reversed(h)) if isinstance(h, list) else []}
