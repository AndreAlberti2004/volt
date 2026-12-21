# ===========================================================================
# MODULE 65_report.py
# ===========================================================================
# ---------------------------------------------------------------------------
# 65_report  [B5]
# The report bundle he sends to Claude (ARCHITECTURE 8, R6 section 3):
#   volt_data/reports/VOLT_relatorio_<YYYYmmdd_HHMM>.zip
#     RESUMO_PARA_CLAUDE.md   paste-ready, target 12,000 chars, hard cap 16,000; never drops sections 0, 2, 4, 8
#     relatorio.html          the same content, human readable (escaped)
#     environment.json, hardware.json, scan.json, catalog_state.json, journal.json, runs.json, ab_results.json,
#     stress.json, selftest.json, tools.json, cleaner.json, errors.json, volt.log (last 2,000 lines),
#     manifest.json (sha256 per file, redactions, truncations), LEIA-ME.txt
# Privacy (R6 3.4): every file goes through _rep_redact_obj / _rep_redact_text: C:\Users\<name> (also JSON-escaped
# and forward-slash forms), user and PC names, MACs, SIDs, e-mails, serials, public IPs. Models, part numbers,
# driver and BIOS versions, game and program names are kept (diagnostic value).
# ---------------------------------------------------------------------------

REPORT_TARGET_CHARS = 12000
REPORT_CAP_CHARS = 16000
REPORT_KEEP = 10
REPORT_LOG_LINES = 2000
REPORT_LATEST_MD = os.path.join(PATHS["reports"], "ultimo_resumo.md")
_REPORT_LOCK = threading.Lock()

_REP_STOP_NAMES = {"root", "admin", "administrator", "administrador", "user", "users", "usuario", "owner", "public",
                   "default", "guest", "test", "system", "claude", "localhost", "windows", "desktop", "home", "pc"}
_REP_USERS_RX = re.compile(r"(?i)([a-z]:(?:\\\\|\\|/)+users(?:\\\\|\\|/)+)(?!<user>)([^\\/:*?\"<>|\r\n]+)")
_REP_HOME_RX = re.compile(r"(?i)(?<![\w.:/])(/home/|/Users/)(?!<user>)([^/\s\"']+)")
_REP_MAC_RX = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")
_REP_SID_RX = re.compile(r"\bS-1-5-21(?:-\d+){1,5}\b")
_REP_EMAIL_RX = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b")
_REP_PUBIP_RX = re.compile(r"(?i)\b((?:public|wan|external|client|my)[ _-]?ip\W{1,6})(\d{1,3}(?:\.\d{1,3}){3})")
_REP_DROP_KEYS = re.compile(r"(?i)^(serial|serials|serialnumber|serial_number|serial_no|uuid|mac|macs|macaddress|"
                            r"mac_address|bssid|ssid|product_key|productkey|sid|user_sid|email|e_mail|public_ip|wan_ip|"
                            r"external_ip|client_ip|my_ip|computer_name|computername|hostname|device_name|username|"
                            r"user_name|token)$")
REPORT_FILES_DOC = [
    ("RESUMO_PARA_CLAUDE.md", L("this summary", "este resumo")),
    ("relatorio.html", L("same content, readable in a browser", "mesmo conteúdo, para abrir no navegador")),
    ("environment.json", L("Python used, versions, admin, Windows build", "Python usado, versões, admin, build do Windows")),
    ("hardware.json", L("hardware as detected", "hardware detectado")),
    ("scan.json", L("latest full scan with raw evidence", "última verificação completa com evidências")),
    ("catalog_state.json", L("every tweak with its state", "cada ajuste com o estado")),
    ("journal.json", L("every change VOLT made, before/after", "toda mudança feita pelo VOLT, antes/depois")),
    ("runs.json", L("benchmark runs", "rodadas de benchmark")),
    ("ab_results.json", L("A/B tests with confidence intervals", "testes A/B com intervalos de confiança")),
    ("stress.json", L("stress test summaries (no raw samples)", "resumos de stress (sem amostras brutas)")),
    ("selftest.json", L("probe self-test", "autoteste das leituras")),
    ("tools.json", L("external tools found / missing", "ferramentas externas encontradas / faltando")),
    ("cleaner.json", L("cleaner and uninstall history", "histórico de limpeza e desinstalação")),
    ("plan.json", L("recommended plan, ranked", "plano recomendado, em ordem")),
    ("errors.json", L("deduplicated errors and warnings", "erros e avisos sem repetição")),
    ("volt.log", L("last 2,000 log lines", "últimas 2.000 linhas do log")),
    ("manifest.json", L("file list, sha256, redactions, truncations", "lista de arquivos, sha256, anonimização, cortes")),
]


# ---- small helpers -------------------------------------------------------------------------------------------------

def _rep_lang():
    lang = settings_get("lang", "pt")
    return lang if lang in ("pt", "en") else "pt"


def _rep_t(text, lang):
    if isinstance(text, dict):
        return str(text.get(lang) or text.get("en") or text.get("pt") or "")
    return "" if text is None else str(text)


def _rep_v(x, unit=""):
    if x is None or x == "":
        return "?"
    if isinstance(x, float):
        x = ("%.2f" % x).rstrip("0").rstrip(".")
    return "%s%s" % (x, unit)


def _rep_val(x, lang="en"):
    """Any value as short text: bilingual dicts in the report language, risk objects by level, lists joined."""
    if isinstance(x, dict):
        if "en" in x or "pt" in x:
            return _rep_t(x, lang)
        if "level" in x:
            return str(x.get("level"))
        return json.dumps(x, ensure_ascii=False, default=str)
    if isinstance(x, (list, tuple)):
        return ", ".join(_rep_val(v, lang) for v in x)
    return _rep_v(x)


def _rep_join(*parts):
    """Joins the non-empty parts; a part is skipped when any of its values is unknown."""
    out = []
    for p in parts:
        if isinstance(p, tuple):
            fmt, vals = p[0], p[1:]
            if any(v is None or v == "" for v in vals):
                continue
            out.append(fmt % vals)
        elif p:
            out.append(p)
    return " ".join(out)


def _rep_g(d, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d.get(k)
    return None


def _rep_cell(x, n=60):
    s = re.sub(r"\s+", " ", str(x if x is not None else "?")).replace("|", "/").strip()
    return s if len(s) <= n else s[:n - 3] + "..."


def _rep_call(name, *args, **kw):
    """Optional cross-module function (name not in the contract): None when absent or failing."""
    fn = globals().get(name)
    if not callable(fn):
        return None
    try:
        return fn(*args, **kw)
    except Exception:
        log_exc("report: %s" % name)
        return None


def _rep_no_dash(s):
    return s.replace("\u2014", "-").replace("\u2013", "-")


# ---- privacy ---------------------------------------------------------------------------------------------------

def _rep_identity():
    users, pcs = set(), set()
    for v in (os.environ.get("USERNAME"), os.environ.get("USER"), os.path.basename(os.path.expanduser("~"))):
        if v:
            users.add(v)
    for v in (os.environ.get("COMPUTERNAME"), os.environ.get("USERDOMAIN")):
        if v:
            pcs.add(v)
    try:
        pcs.add(socket.gethostname())
    except Exception:
        pass
    if DEMO:
        users.add("andre")
        pcs.add("andr-alberti")
    users = sorted((u for u in users if u and len(u) >= 3 and u.lower() not in _REP_STOP_NAMES), key=len, reverse=True)
    pcs = sorted((p for p in pcs if p and len(p) >= 3 and p.lower() not in _REP_STOP_NAMES), key=len, reverse=True)
    rx = []
    for p in pcs:
        rx.append((re.compile(r"(?i)(?<![\w<-])%s(?![\w>-])" % re.escape(p)), "<pc>"))
    for u in users:
        rx.append((re.compile(r"(?i)(?<![\w<])%s(?![\w>])" % re.escape(u)), "<user>"))
    return {"rx": rx, "n_users": len(users), "n_pcs": len(pcs)}


def _rep_redact_text(s, ident):
    if not s:
        return s
    s = anonymize_path(s)
    s = _REP_USERS_RX.sub(lambda m: m.group(1) + "<user>", s)
    s = _REP_HOME_RX.sub(lambda m: m.group(1) + "<user>", s)
    for rx, rep in ident["rx"]:
        s = rx.sub(rep, s)
    s = _REP_MAC_RX.sub("<mac>", s)
    s = _REP_SID_RX.sub("<sid>", s)
    s = _REP_EMAIL_RX.sub("<email>", s)
    s = _REP_PUBIP_RX.sub(lambda m: m.group(1) + "<ip>", s)
    return _rep_no_dash(s)


def _rep_redact_obj(o, ident):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            ks = _rep_redact_text(str(k), ident)
            if _REP_DROP_KEYS.match(str(k)) and v not in (None, "", [], {}):
                out[ks] = "<removed>"
            else:
                out[ks] = _rep_redact_obj(v, ident)
        return out
    if isinstance(o, (list, tuple)):
        return [_rep_redact_obj(v, ident) for v in o]
    if isinstance(o, str):
        return _rep_redact_text(o, ident)
    return o


# ---- data gathering ----------------------------------------------------------------------------------------------

def report_environment():
    """Python used, versions, admin, Windows build (environment.json)."""
    import locale
    prefix = sys.prefix
    base = getattr(sys, "base_prefix", prefix)
    exe = sys.executable or ""
    if os.path.isdir(os.path.join(prefix, "conda-meta")):
        kind = "conda env" if os.path.basename(os.path.dirname(prefix)).lower() == "envs" else "conda base"
    elif prefix != base:
        kind = "venv"
    elif "windowsapps" in exe.lower():
        kind = "microsoft store"
    elif IS_WIN:
        kind = "python.org or other"
    else:
        kind = "system"
    admin = None
    try:
        admin = bool(ADMIN)
    except NameError:
        pass
    osd = {}
    try:
        osd = os_info() or {}
    except Exception:
        osd = {}
    acp = oem = None
    if IS_WIN:
        try:
            acp = ctypes.windll.kernel32.GetACP()
            oem = ctypes.windll.kernel32.GetOEMCP()
        except Exception:
            pass
    mods = {}
    for name, m in (("psutil", psutil), ("numpy", np)):
        mods[name] = getattr(m, "__version__", "present") if m is not None else None
    cands = read_json(os.path.join(DATA_DIR, "python_candidates.json"), None)
    return {
        "python": {"exe": exe, "version": platform.python_version(), "sys_version": sys.version,
                   "implementation": platform.python_implementation(), "prefix": prefix, "base_prefix": base,
                   "kind": kind, "bits": struct.calcsize("P") * 8, "isolated": bool(getattr(sys.flags, "isolated", 0)),
                   "conda_env": os.environ.get("CONDA_DEFAULT_ENV"), "path_head": [p for p in sys.path[:6] if p]},
        "volt": {"version": APP_VERSION, "base_dir": BASE_DIR, "data_dir": DATA_DIR, "demo": DEMO, "dry": DRY_RUN,
                 "argv": sys.argv[1:], "launcher": os.environ.get("VOLT_LAUNCHER"), "pid": os.getpid()},
        "windows": {"caption": osd.get("caption"), "build": osd.get("build"), "ubr": osd.get("ubr"),
                    "display_version": osd.get("display_version"), "edition": osd.get("edition"),
                    "platform": platform.platform()},
        "admin": admin,
        "locale": {"preferred_encoding": locale.getpreferredencoding(False), "acp": acp, "oemcp": oem,
                   "stdout": getattr(sys.stdout, "encoding", None)},
        "modules": mods,
        "python_candidates": cands,
        "created": now_iso(),
    }


def _rep_strip_raw(o, depth=0):
    """Drops long raw sample arrays (stress telemetry, frametimes) so the bundle stays small."""
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if isinstance(v, list) and len(v) > 60 and str(k).lower() in ("samples", "series", "raw", "frames", "frametimes",
                                                                          "frametime_ms_raw", "telemetry", "ticks", "values"):
                out[k] = "<%d raw samples dropped>" % len(v)
            else:
                out[k] = _rep_strip_raw(v, depth + 1)
        return out
    if isinstance(o, list):
        return [_rep_strip_raw(v, depth + 1) for v in o[:500]]
    return o


def _rep_read_dir(folder, exclude=()):
    """Records from every *.json / *.jsonl in a folder (lists flattened), newest file last."""
    out = []
    try:
        names = sorted(os.listdir(folder), key=lambda n: os.path.getmtime(os.path.join(folder, n)))
    except OSError:
        return out
    for n in names:
        if n in exclude or n.startswith("."):
            continue
        p = os.path.join(folder, n)
        if n.endswith(".jsonl"):
            out.extend(read_jsonl(p))
        elif n.endswith(".json"):
            d = read_json(p, None)
            if isinstance(d, list):
                out.extend(x for x in d if isinstance(x, dict))
            elif isinstance(d, dict):
                inner = d.get("runs") or d.get("items") or d.get("results")
                if isinstance(inner, list):
                    out.extend(x for x in inner if isinstance(x, dict))
                else:
                    out.append(d)
    return out


def _rep_first_list(*vals):
    for v in vals:
        if isinstance(v, dict):
            v = v.get("runs") or v.get("items") or v.get("results") or v.get("history")
        if isinstance(v, list):
            return v
    return None


def _rep_sort_when(rows):
    """Oldest first (B4 returns newest first); rows without 'when' keep their order at the start."""
    return sorted(rows, key=lambda r: str(r.get("when") or ""))


def _rep_tail_log(n=REPORT_LOG_LINES):
    lines = []
    for p in (LOG_FILE + ".1", LOG_FILE):
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                lines.extend(f.read().splitlines())
        except OSError:
            pass
    return lines[-n:]


def _rep_errors(lines, jobs):
    """Deduplicated ERROR / WARN lines with counts, plus failed jobs."""
    agg = collections.OrderedDict()
    for line in lines:
        m = re.match(r"^(\S+ \S+)\s+(ERROR|WARN)\s+(.*)$", line)
        if not m:
            continue
        msg = re.sub(r"\d{2,}", "N", m.group(3))[:180]
        k = (m.group(2), msg)
        if k not in agg:
            agg[k] = {"level": m.group(2).lower(), "msg": m.group(3)[:300], "count": 0, "first": m.group(1), "last": m.group(1)}
        agg[k]["count"] += 1
        agg[k]["last"] = m.group(1)
    out = sorted(agg.values(), key=lambda e: (e["level"] != "error", -e["count"]))
    for j in jobs or []:
        if j.get("status") == "error":
            out.insert(0, {"level": "job", "msg": "%s: %s" % (j.get("kind"), _rep_t(j.get("error"), "en")), "count": 1,
                           "first": j.get("started"), "last": j.get("ended")})
    return out


def report_gather():
    """Everything the bundle needs, read from the other modules (never raises; failures are listed)."""
    ctx = {"gather_errors": [], "when": now_iso()}

    def step(name, fn, default=None):
        try:
            v = fn()
            return default if v is None else v
        except Exception as e:
            ctx["gather_errors"].append("%s: %s" % (name, e))
            return default

    ctx["env"] = step("environment", report_environment, {})
    ctx["scan"] = step("scan", lambda: scan_latest(), None) or read_json(os.path.join(PATHS["scans"], "latest.json"), None)
    scan = ctx["scan"] or {}
    ctx["hw"] = scan.get("hw") or step("hardware", lambda: hw_detect(), {}) or {}
    ctx["catalog"] = step("catalog", lambda: cat_items(scan or None), [])
    jl = step("journal", lambda: journal_list(), {})
    ctx["journal"] = (jl.get("entries") if isinstance(jl, dict) else jl) or []
    ctx["journal_counts"] = jl.get("counts") if isinstance(jl, dict) else None
    runs = _rep_first_list(_rep_call("bench_runs_list"), _rep_call("bench_runs"), _rep_call("bench_list_runs"))
    if runs is None:
        runs = _rep_read_dir(PATHS["runs"], exclude=("ab_results.json",))
    ab = _rep_first_list(_rep_call("bench_ab_results"), _rep_call("lab_results"))
    if ab is None:
        ab = read_json(os.path.join(PATHS["runs"], "ab_results.json"), []) or []
    ctx["ab"] = _rep_sort_when([a for a in ab if isinstance(a, dict)])
    ctx["runs"] = _rep_sort_when([r for r in runs if isinstance(r, dict) and r.get("type") != "ab"])
    st = _rep_first_list(_rep_call("stress_history"), _rep_call("stress_list"))
    if st is None:
        st = _rep_read_dir(PATHS["stress"])
    ctx["stress"] = _rep_sort_when([x for x in _rep_strip_raw(st) if isinstance(x, dict)])
    ctx["selftest"] = read_json(os.path.join(DATA_DIR, "selftest.json"), None)
    ctx["tools"] = step("tools", lambda: tools_status(), [])
    ctx["log"] = _rep_tail_log()
    ctx["jobs"] = step("jobs", jobs_list, [])
    ctx["errors"] = _rep_errors(ctx["log"], ctx["jobs"])
    ctx["clean_log"] = read_json(os.path.join(DATA_DIR, "clean_log.json"), []) or []
    ctx["uninstalls"] = read_json(os.path.join(DATA_DIR, "uninstall_log.json"), []) or []
    ctx["plan"] = step("plan", lambda: adv_plan(scan or None, settings_get("profile", "competitive")), []) if scan else []
    ctx["recycle"] = step("recycle", lambda: clean_recycle_info(), None)
    return ctx


# ---- summary (RESUMO_PARA_CLAUDE.md) -----------------------------------------------------------------------------

def _rep_age(when):
    try:
        t = datetime.strptime(str(when)[:19].replace(" ", "T"), "%Y-%m-%dT%H:%M:%S")
        d = datetime.now() - t
        if d.days >= 1:
            return "%d d" % d.days
        return "%d h" % (d.seconds // 3600)
    except Exception:
        return "?"


def _rep_sec_context(ctx, lang, T):
    env, scan = ctx["env"] or {}, ctx["scan"] or {}
    py = env.get("python") or {}
    w = env.get("windows") or {}
    out = ["- VOLT %s | %s | demo %s, dry run %s | %s: %s" % (
        APP_VERSION, ctx["when"], "yes" if DEMO else "no", "yes" if DRY_RUN else "no", T("elevated", "admin"),
        {True: T("yes", "sim"), False: T("NO", "NÃO"), None: "?"}.get(env.get("admin")))]
    out.append("- python %s (%s, %s bit) at %s | psutil %s, numpy %s" % (
        py.get("version"), py.get("kind"), py.get("bits"), py.get("exe"),
        (env.get("modules") or {}).get("psutil") or T("missing", "ausente"),
        (env.get("modules") or {}).get("numpy") or T("missing", "ausente")))
    out.append("- Windows %s build %s.%s %s" % (_rep_v(w.get("caption")), _rep_v(w.get("build")), _rep_v(w.get("ubr")),
                                                 w.get("display_version") or ""))
    runs = ctx["runs"] or []
    last_run = runs[-1].get("when") if runs else None
    st = ctx["stress"] or []
    out.append("- %s: scan %s (%s), %s %s, stress %s, tier %s" % (
        T("data age", "idade dos dados"), _rep_v(scan.get("when")), _rep_age(scan.get("when")) if scan else "-",
        T("last run", "última rodada"), _rep_v(last_run), _rep_v(st[-1].get("when") if st else None),
        _rep_v(scan.get("tier"))))
    if ctx["gather_errors"]:
        out.append("- %s: %s" % (T("could not read", "não consegui ler"), "; ".join(ctx["gather_errors"])[:300]))
    return out


def _rep_sec_machine(ctx, lang, T):
    hw = ctx["hw"] or {}
    out = []
    out.append("- " + _rep_join(("CPU %s", hw.get("cpu")), ("(%sP+%sE,", hw.get("p_cores"), hw.get("e_cores")),
                                 ("%sC/%sT)", hw.get("cores"), hw.get("threads")),
                                 ("| RAM %s GB", hw.get("ram_gb")), ("%s MT/s", _rep_g(hw, "ram_mts", "ram_speed")),
                                 ("(SPD %s,", _rep_g(hw, "ram_spd_mts", "ram_rated")), ("CPU max %s)", hw.get("cpu_max_mem_mts")),
                                 ("%s sticks,", hw.get("ram_sticks")), ("dual channel %s", hw.get("ram_dual_channel"))))
    gpus = hw.get("gpus") or ([{"name": hw.get("gpu"), "driver": hw.get("gpu_driver")}] if hw.get("gpu") else [])
    for g in gpus:
        out.append("- " + _rep_join(("GPU %s", g.get("name")), ("driver %s", g.get("driver")), ("(%s)", g.get("driver_date")),
                                     "discrete" if g.get("discrete") else "", ("VRAM %s MB", g.get("vram_mb"))))
    out.append("- " + _rep_join(("%s |", hw.get("model")), ("board %s", hw.get("board")), ("BIOS %s", hw.get("bios")),
                                 ("(%s)", hw.get("bios_date")), ("| %s", _rep_g(hw, "os_caption", "os")),
                                 ("build %s", hw.get("os_build")), ("UBR %s", hw.get("os_ubr")), ("| hybrid %s", hw.get("hybrid"))))
    for d in sorted(hw.get("displays") or [], key=lambda x: not x.get("primary")):
        out.append("- " + _rep_join(("display %s", str(d.get("device") or d.get("name") or "").replace("\\\\.\\", "")),
                                     ("%sx%s", d.get("width"), d.get("height")), ("@ %s Hz", d.get("hz")),
                                     ("(max %s)", d.get("max_hz")), ("on %s", d.get("adapter")),
                                     ("via %s", d.get("output_tech") or d.get("connector")),
                                     "PRIMARY" if d.get("primary") else "", "internal" if d.get("internal") else ""))
    facts = (ctx["scan"] or {}).get("facts") or {}
    for d in (facts.get("drives") or [])[:3]:
        if isinstance(d, dict):
            tot, free = safe_float(d.get("total"), 0) or 0, safe_float(d.get("free"), 0) or 0
            out.append("- " + _rep_join(("disk %s", d.get("letter")), ("%s", d.get("model")), ("%s:", d.get("bus")),
                                         ("%s free of %s", fmt_bytes(free), fmt_bytes(tot)) if tot else "",
                                         ("(%s%% used),", ("%.1f" % (100.0 * (tot - free) / tot)) if tot else None),
                                         ("health %s", d.get("health")), ("temp %s C", d.get("temp_c")),
                                         ("wear %s%%", d.get("wear_pct"))))
    ac = [a.get("name") for a in (hw.get("anticheats") or []) if isinstance(a, dict) and a.get("present", True)]
    if ac:
        out.append("- anti-cheats: %s" % ", ".join(str(a) for a in ac))
    return out


def _rep_sec_verdict(ctx, lang, T):
    scan = ctx["scan"] or {}
    if not scan:
        return [T("No scan yet. Run the full scan in VOLT, then build the report again.",
                  "Ainda não há verificação. Rode a verificação completa no VOLT e gere o relatório de novo.")]
    sc = scan.get("score") or {}
    pillars = sc.get("pillars") or [{"id": k, "score": v} for k, v in (sc.get("by_cat") or sc.get("sub") or {}).items()]
    out = ["- %s %s/100 (%s), %s %s%%%s | %s" % (
        T("score", "nota"), _rep_v(sc.get("total")), _rep_t(sc.get("band_label"), lang) or "?", T("coverage", "cobertura"),
        _rep_v(sc.get("coverage_pct")), (", capped at %s" % sc["capped_at"]) if sc.get("capped_at") else "",
        ", ".join("%s %s" % (p.get("id"), _rep_v(p.get("score"))) for p in pillars))]
    if scan.get("verdict"):
        out.append("- " + _rep_t(scan.get("verdict"), lang))
    for a in (scan.get("top_actions") or [])[:5]:
        out.append("- %s: %s %s" % (T("action", "ação"), _rep_t(a.get("title"), lang),
                                    ("(" + _rep_t(a.get("gain_short") or a.get("why"), lang) + ")") if (a.get("gain_short") or a.get("why")) else ""))
    return out


def _rep_sec_health(ctx, lang, T):
    checks = [c for c in ((ctx["scan"] or {}).get("checks") or []) if isinstance(c, dict)]
    bad = [c for c in checks if c.get("status") in ("fail", "warn", "error")]
    rank = {"fail": 0, "error": 1, "warn": 2}
    bad.sort(key=lambda c: (rank.get(c.get("status"), 3), -(safe_float(c.get("impact"), 0) or 0)))
    if not bad:
        n = len(checks)
        return [T("No failing or warning checks (%d checks)." % n, "Nenhum item com falha ou aviso (%d itens)." % n)] if n else []
    out = ["| status | id | %s | %s | %s | %s |" % (T("check", "item"), T("value", "valor"), T("expected", "esperado"),
                                                     T("evidence", "evidência")), "|---|---|---|---|---|---|"]
    for c in bad:
        out.append("| %s | %s | %s | %s | %s | %s |" % (
            c.get("status"), _rep_cell(c.get("id"), 14), _rep_cell(_rep_t(c.get("title"), lang), 48),
            _rep_cell(_rep_val(c.get("value"), lang), 40), _rep_cell(_rep_val(c.get("expected"), lang), 30),
            _rep_cell(_rep_t(c.get("evidence"), lang), 70)))
    return out


def _rep_sec_changes(ctx, lang, T):
    out = []
    ents = [e for e in ctx["journal"] if isinstance(e, dict)]
    if ents:
        out += ["| %s | %s | %s | %s | %s | %s |" % (T("change", "mudança"), T("before", "antes"), T("after", "depois"),
                                                     "status", "reboot", T("when", "quando")), "|---|---|---|---|---|---|"]
        for e in ents:
            st = e.get("status")
            if e.get("kept"):
                st = "%s, kept v2" % st
            out.append("| %s | %s | %s | %s | %s | %s |" % (
                _rep_cell(_rep_t(e.get("label"), lang) or e.get("target"), 60), _rep_cell(_rep_t(e.get("before_text"), lang) or e.get("before"), 28),
                _rep_cell(_rep_t(e.get("after_text"), lang) or e.get("after"), 28), _rep_cell(st, 22),
                "pending" if e.get("pending_reboot") else ("yes" if e.get("reboot") else "no"), _rep_cell(e.get("when"), 19)))
    else:
        out.append(T("- The journal has no changes.", "- O diário não tem mudanças."))
    for c in (ctx["clean_log"] or [])[-5:]:
        items = c.get("items") or {}
        skipped = ["%s=%s" % (k, v.get("status")) for k, v in items.items()
                   if v.get("status") not in ("cleaned", "partial", "simulated", "nothing")]
        out.append("- %s %s: %s %s, %d %s%s%s" % (
            T("cleaner", "limpeza"), c.get("when"), T("freed", "liberou"), fmt_bytes(c.get("freed")), c.get("deleted", 0),
            T("files", "arquivos"), (" | " + T("NOT cleaned: ", "NÃO limpo: ") + ", ".join(skipped)) if skipped else "",
            " | " + T("simulated", "simulado") if c.get("dry") else ""))
        if c.get("irreversible"):
            out.append("  - %s: %s" % (T("irreversible (cannot be undone)", "irreversível (não dá para desfazer)"),
                                       ", ".join(c["irreversible"])))
    for u in (ctx["uninstalls"] or [])[-5:]:
        out.append("- %s %s: %s (%s, %s)" % (T("uninstall", "desinstalação"), u.get("when"), u.get("name"), u.get("status"),
                                             T("irreversible", "irreversível")))
    return out


def _rep_synth_text(sy):
    cpu, mem, disk, tm = (sy.get("cpu") or {}), (sy.get("memory") or {}), (sy.get("disk") or {}), (sy.get("timer") or {})
    res = tm.get("resolution") or {}
    return _rep_join(("sha256 %s MB/s (all threads),", cpu.get("sha256_nt_mbs")), ("zlib %s MB/s,", cpu.get("zlib_nt_mbs")),
                     ("numpy %s GFLOPS,", cpu.get("numpy_gflops")), ("Python copy %s GB/s,", mem.get("copy_nt_gbs")),
                     ("disk %s/%s MB/s write/read", disk.get("seq_write_mbs"), disk.get("seq_read_mbs")),
                     ("(%s),", disk.get("method")), ("4K Q1 %s IOPS,", disk.get("rnd4k_q1_iops")),
                     ("timer %s ms,", res.get("cur_ms")), ("sleep(1) p99 %s ms", tm.get("sleep1_python_p99_ms")))


def _rep_metric_text(m):
    if not isinstance(m, dict):
        return ""
    if isinstance(m.get("synthetic"), dict) and not m.get("metrics"):
        return _rep_synth_text(m["synthetic"])
    if isinstance(m.get("metrics"), dict) and m.get("metrics"):
        m = m["metrics"]
    parts = []
    for k in ("avg_fps", "p1_low", "p01_low", "p1_low_avg", "stutter_pct", "score", "cpu_single", "cpu_multi", "gflops"):
        if m.get(k) is not None:
            parts.append("%s %s" % (k, _rep_v(m.get(k))))
    ft = m.get("frametime_ms")
    if isinstance(ft, dict) and ft.get("p99") is not None:
        parts.append("ft p99 %s ms" % _rep_v(ft.get("p99")))
    if not parts:
        for k, v in list(m.items())[:5]:
            if isinstance(v, (int, float)):
                parts.append("%s %s" % (k, _rep_v(v)))
    return ", ".join(parts)


def _rep_sec_measure(ctx, lang, T):
    out = []
    ab = [a for a in (ctx["ab"] or []) if isinstance(a, dict)]
    if ab:
        out += ["| A/B | metric | delta | CI 95%% | noise | n | verdict |".replace("%%", "%"), "|---|---|---|---|---|---|---|"]
        for a in ab[-12:]:
            n = len(a.get("runs") or []) or a.get("n")
            out.append("| %s | %s | %s%% | %s..%s | %s%% | %s | %s |" % (
                _rep_cell(a.get("target") or a.get("label"), 30), _rep_cell(a.get("metric"), 16), _rep_v(a.get("delta_pct")),
                _rep_v(a.get("ci_low")), _rep_v(a.get("ci_high")), _rep_v(a.get("noise_pct")), _rep_v(n),
                _rep_cell(a.get("verdict"), 14)))
    runs = [r for r in (ctx["runs"] or []) if isinstance(r, dict)]
    for r in runs[-10:]:
        out.append("- %s %s %s%s: %s" % (_rep_v(r.get("when")), _rep_v(r.get("type")), _rep_cell(r.get("label") or "", 30),
                                        (" [%s]" % r.get("game")) if r.get("game") else "",
                                        _rep_metric_text(r)))
    if not out:
        out.append(T("- No measurement yet (no benchmark, capture or A/B test).",
                     "- Nenhuma medição ainda (sem benchmark, captura ou teste A/B)."))
    return out


def _rep_sec_open(ctx, lang, T):
    plan = [p for p in (ctx["plan"] or []) if isinstance(p, dict)]
    out = []
    if plan:
        out += ["| # | %s | %s | %s | risk | reboot | auto |" % (T("item", "item"), T("why", "por quê"), T("expected", "esperado")),
                "|---|---|---|---|---|---|---|"]
        for i, p in enumerate(plan, 1):
            out.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                p.get("order", i), _rep_cell(_rep_t(p.get("title"), lang), 44), _rep_cell(_rep_t(p.get("why"), lang), 50),
                _rep_cell(_rep_val(p.get("expected"), lang), 36), _rep_cell(_rep_val(p.get("risk"), lang), 10),
                "yes" if p.get("reboot") else "no",
                "yes" if p.get("auto") else "no"))
        return out
    cat = [c for c in (ctx["catalog"] or []) if isinstance(c, dict) and c.get("applicable") and c.get("state") in ("off", "partial")]
    for c in cat[:15]:
        exp = c.get("expected") or {}
        meas = c.get("measured")
        out.append("- %s (%s): %s, %s" % (_rep_t(c.get("name"), lang), c.get("id"), _rep_t(c.get("param"), lang)[:60],
                                         ("measured %s%%" % _rep_v((meas or {}).get("delta_pct"))) if meas else
                                         ("estimated %s..%s %s" % (_rep_v(exp.get("low")), _rep_v(exp.get("high")), exp.get("unit") or ""))))
    return out


def _rep_sec_stress(ctx, lang, T):
    out = []
    for s in [x for x in (ctx["stress"] or []) if isinstance(x, dict)][-8:]:
        v = s.get("verdicts") or s.get("verdict") or {}
        vt = ", ".join("%s %s" % (k, _rep_t(x, lang) if isinstance(x, dict) else x) for k, x in v.items()) if isinstance(v, dict) else _rep_t(v, lang)
        errs = s.get("errors")
        if isinstance(errs, dict) and not any(errs.values()):
            errs = None
        out.append("- %s %s %ss %s: %s%s" % (_rep_v(s.get("when")), _rep_v(s.get("kind")), _rep_v(_rep_g(s, "seconds", "duration")),
                                             _rep_v(s.get("status")), vt,
                                         (" | errors %s" % json.dumps(errs, default=str)[:80]) if errs else ""))
        for f in [f for f in (s.get("findings") or []) if isinstance(f, dict) and f.get("status") not in ("pass", "ok")][:3]:
            out.append("  - %s %s: %s" % (f.get("part"), f.get("status"), _rep_t(f.get("title"), lang)))
        for flag in (s.get("validity") or s.get("flags") or s.get("notes") or [])[:3]:
            out.append("  - %s" % _rep_t(flag, lang))
    return out


def _rep_sec_problems(ctx, lang, T):
    out = []
    for e in (ctx["errors"] or [])[:14]:
        out.append("- %dx [%s] %s" % (e.get("count", 1), e.get("level"), _rep_cell(e.get("msg"), 170)))
    scan_errs = (ctx["scan"] or {}).get("errors") or []
    for e in scan_errs[:6]:
        out.append("- scan: %s" % _rep_cell(e if not isinstance(e, dict) else "%s: %s" % (e.get("section"), e.get("error")), 170))
    if not out:
        out.append(T("- No errors in the log.", "- Nenhum erro no log."))
    return out


def _rep_sec_selftest(ctx, lang, T):
    st = ctx["selftest"]
    if not st:
        return [T("- No self-test file (run VOLT with --selftest).", "- Sem arquivo de autoteste (rode o VOLT com --selftest).")]
    res = st.get("results") if isinstance(st, dict) else st
    if isinstance(res, dict):
        res = [dict(v, name=k) if isinstance(v, dict) else {"name": k, "status": v} for k, v in res.items()]
    res = [r for r in (res or []) if isinstance(r, dict)]
    counts = collections.Counter(str(r.get("status")) for r in res)
    out = ["- %d probes: %s | %s" % (len(res), ", ".join("%s %d" % kv for kv in counts.most_common()),
                                     _rep_v(st.get("when") if isinstance(st, dict) else None))]
    for r in [r for r in res if r.get("status") not in ("ok", "pass", "skipped", "skip")][:10]:
        out.append("- %s: %s %s" % (r.get("name"), r.get("status"), _rep_cell(r.get("error") or r.get("detail") or "", 120)))
    return out


def _rep_sec_tools(ctx, lang, T):
    tools = [t for t in (ctx["tools"] or []) if isinstance(t, dict)]
    if not tools:
        return []
    found = ["%s %s" % (t.get("name") or t.get("id"), t.get("version") or "") for t in tools if t.get("found")]
    missing = [str(t.get("name") or t.get("id")) for t in tools if t.get("found") is False]
    return ["- %s: %s" % (T("found", "encontradas"), ", ".join(x.strip() for x in found) or "-"),
            "- %s: %s" % (T("missing", "faltando"), ", ".join(missing) or "-")]


def _rep_sec_python(ctx, lang, T):
    env = ctx["env"] or {}
    py = env.get("python") or {}
    loc = env.get("locale") or {}
    out = ["- %s | prefix %s | base %s | conda env %s" % (_rep_cell(py.get("sys_version"), 70), py.get("prefix"),
                                                          py.get("base_prefix"), _rep_v(py.get("conda_env"))),
           "- encoding %s, ACP %s, OEM %s, launcher %s, argv %s" % (_rep_v(loc.get("preferred_encoding")), _rep_v(loc.get("acp")),
                                                                    _rep_v(loc.get("oemcp")), _rep_v((env.get("volt") or {}).get("launcher")),
                                                                    " ".join((env.get("volt") or {}).get("argv") or []) or "-")]
    cands = env.get("python_candidates")
    if isinstance(cands, dict):
        cands = cands.get("candidates")
    for c in (cands or [])[:6]:
        if isinstance(c, dict):
            out.append("- %s: %s %s, ok %s %s" % (_rep_v(c.get("source") or c.get("kind")), _rep_cell(c.get("path"), 60),
                                                 _rep_v(c.get("version")), _rep_v(c.get("probe_ok")), _rep_cell(c.get("error") or "", 60)))
    return out


def _rep_sec_thinks(ctx, lang, T):
    """'What I (VOLT) think is worth a look': plain heuristics over the gathered data."""
    out = []
    env, scan = ctx["env"] or {}, ctx["scan"] or {}
    if env.get("admin") is False:
        out.append(T("VOLT ran WITHOUT Administrator: services, SMART and power readings are incomplete.",
                     "O VOLT rodou SEM Administrador: leituras de serviços, SMART e energia ficaram incompletas."))
    if not scan:
        out.append(T("There is no scan: run the full scan first.", "Não há verificação: rode a verificação completa primeiro."))
    else:
        age = _rep_age(scan.get("when"))
        if age.endswith(" d") and safe_int(age.split()[0], 0) >= 7:
            out.append(T("The scan is %s old; run it again before judging." % age, "A verificação tem %s; rode de novo antes de concluir." % age))
        fails = sorted([c for c in scan.get("checks") or [] if isinstance(c, dict) and c.get("status") == "fail"],
                       key=lambda c: -(safe_float(c.get("impact"), 0) or 0))
        for c in fails[:3]:
            out.append(T("High-impact failure: %s (value %s)." % (_rep_t(c.get("title"), "en"), _rep_cell(_rep_val(c.get("value"), "en"), 80)),
                         "Falha de alto impacto: %s (valor %s)." % (_rep_t(c.get("title"), "pt"), _rep_cell(_rep_val(c.get("value"), "pt"), 80))))
        cov = (scan.get("score") or {}).get("coverage_pct")
        if cov is not None and cov < 60:
            out.append(T("Only %s%% of the checks were measured: the score is provisional." % cov,
                         "Só %s%% dos itens foram medidos: a nota é provisória." % cov))
    inc = [a for a in ctx["ab"] or [] if isinstance(a, dict) and a.get("verdict") == "inconclusive"]
    if inc:
        out.append(T("%d A/B test(s) inconclusive: more runs are needed before deciding." % len(inc),
                     "%d teste(s) A/B inconclusivo(s): precisa de mais rodadas antes de decidir." % len(inc)))
    if not (ctx["runs"] or ctx["ab"]):
        out.append(T("No measurement on this PC yet: every gain shown is an estimate from literature.",
                     "Nenhuma medição neste PC ainda: todo ganho mostrado é estimativa da literatura."))
    failed = [e for e in ctx["journal"] if isinstance(e, dict) and e.get("status") == "failed"]
    if failed:
        out.append(T("%d change(s) failed to apply (see section 4)." % len(failed), "%d mudança(s) falharam (veja a seção 4)." % len(failed)))
    pend = [e for e in ctx["journal"] if isinstance(e, dict) and e.get("pending_reboot")]
    if pend:
        out.append(T("%d change(s) wait for a Windows restart to take effect." % len(pend),
                     "%d mudança(s) esperam reiniciar o Windows para valer." % len(pend)))
    kept = [e for e in ctx["journal"] if isinstance(e, dict) and e.get("source") == "legacy_v2" and e.get("status") == "applied"]
    if kept:
        out.append(T("%d VOLT 2 change(s) are still active (kept, undoable one by one)." % len(kept),
                     "%d mudança(s) do VOLT 2 continuam ativas (mantidas, dá para desfazer uma a uma)." % len(kept)))
    last_clean = (ctx["clean_log"] or [{}])[-1] if ctx["clean_log"] else {}
    adm = [k for k, v in (last_clean.get("items") or {}).items() if v.get("status") == "admin_skipped"]
    if adm:
        out.append(T("Cleaner items skipped for lack of admin: %s." % ", ".join(adm),
                     "Itens da limpeza pulados por falta de admin: %s." % ", ".join(adm)))
    rb = ctx.get("recycle")
    if isinstance(rb, (list, tuple)) and rb and (rb[0] or 0) > 5 * 1024 ** 3:
        out.append(T("Recycle Bin holds %s (never cleaned automatically)." % fmt_bytes(rb[0]),
                     "A Lixeira tem %s (nunca é limpa automaticamente)." % fmt_bytes(rb[0])))
    for d in ((scan.get("facts") or {}).get("drives") or []):
        if isinstance(d, dict):
            tot, free = safe_float(d.get("total"), 0) or 0, safe_float(d.get("free"), 0) or 0
            if tot and (tot - free) / tot > 0.85:
                out.append(T("Disk %s is %.0f%% full." % (d.get("letter"), 100.0 * (tot - free) / tot),
                             "O disco %s está %.0f%% cheio." % (d.get("letter"), 100.0 * (tot - free) / tot)))
    errs = [e for e in ctx["errors"] or [] if e.get("level") in ("error", "job")]
    if errs:
        out.append(T("Most frequent error: %s (%dx)." % (_rep_cell(errs[0]["msg"], 120), errs[0]["count"]),
                     "Erro mais frequente: %s (%dx)." % (_rep_cell(errs[0]["msg"], 120), errs[0]["count"])))
    pm = [t for t in ctx["tools"] or [] if isinstance(t, dict) and t.get("id") == "presentmon" and t.get("found") is False]
    if pm:
        out.append(T("PresentMon is missing: in-game frametime capture is not possible yet.",
                     "PresentMon não encontrado: ainda não dá para capturar frametimes nos jogos."))
    return ["- " + x for x in out] or [T("- Nothing stands out.", "- Nada se destaca.")]


def _rep_sec_files(ctx, lang, T):
    return [", ".join(n for n, _d in REPORT_FILES_DOC)]


REPORT_SECTIONS = [
    # id, title, budget chars, protected (never dropped), json file with the full data
    ("context", L("0. Run context", "0. Contexto da execução"), 700, True, "environment.json", _rep_sec_context),
    ("machine", L("1. Machine", "1. Máquina"), 1300, False, "hardware.json", _rep_sec_machine),
    ("verdict", L("2. Verdict", "2. Veredito"), 900, True, "scan.json", _rep_sec_verdict),
    ("health", L("3. Health checks failing or warning", "3. Itens com falha ou aviso"), 2400, False, "scan.json", _rep_sec_health),
    ("changes", L("4. Changes VOLT made", "4. Mudanças feitas pelo VOLT"), 2200, True, "journal.json", _rep_sec_changes),
    ("measure", L("5. Measurements (A/B and benchmarks)", "5. Medições (A/B e benchmarks)"), 1600, False, "runs.json", _rep_sec_measure),
    ("open", L("6. Still open, ranked", "6. Ainda em aberto, em ordem"), 1500, False, "plan.json", _rep_sec_open),
    ("stress", L("7. Stress tests", "7. Testes de stress"), 900, False, "stress.json", _rep_sec_stress),
    ("problems", L("8. Problems VOLT hit", "8. Problemas que o VOLT encontrou"), 1300, True, "errors.json", _rep_sec_problems),
    ("selftest", L("9. Self-test", "9. Autoteste"), 600, False, "selftest.json", _rep_sec_selftest),
    ("tools", L("10. External tools", "10. Ferramentas externas"), 500, False, "tools.json", _rep_sec_tools),
    ("python", L("11. Python environment", "11. Ambiente Python"), 700, False, "environment.json", _rep_sec_python),
    ("thinks", L("12. What I (VOLT) think is worth a look", "12. O que eu (VOLT) acho que vale olhar"), 1100, False, None, _rep_sec_thinks),
    ("files", L("13. Files in the zip", "13. Arquivos no zip"), 400, False, None, _rep_sec_files),
]


def _rep_fit(lines, budget, more_ref, T):
    """Keeps whole lines up to budget chars; the rest becomes '+N more in <file>'. Table headers are kept."""
    out, used, cut = [], 0, 0
    for i, line in enumerate(lines):
        if used + len(line) + 1 > budget and i >= 2:
            cut = len(lines) - i
            break
        out.append(line)
        used += len(line) + 1
    if cut:
        out.append(T("+%d more in %s" % (cut, more_ref or "the zip"), "+%d a mais em %s" % (cut, more_ref or "o zip")))
    return out, cut


def report_summary_md(ctx=None, lang=None, bundle_name=None):
    """-> (markdown text, truncations list). Budgets shrink until the text fits the 12k target; the 16k cap is hard."""
    ctx = ctx or report_gather()
    lang = lang or _rep_lang()

    def T(en, pt):
        return pt if lang == "pt" else en

    ident = _rep_identity()
    built = []
    for sid, title, budget, protected, ref, fn in REPORT_SECTIONS:
        try:
            lines = [_rep_redact_text(_rep_no_dash(str(x)), ident) for x in (fn(ctx, lang, T) or [])]
        except Exception as e:
            log_exc("report section %s" % sid)
            lines = ["- (%s: %s)" % (T("section failed", "seção falhou"), e)]
        built.append([sid, _rep_t(title, lang), budget, protected, ref, lines])
    head = ["# VOLT: %s" % T("report for Claude", "relatório para o Claude"),
            "schema 3.0 | VOLT %s | %s%s" % (APP_VERSION, ctx.get("when"), (" | " + bundle_name) if bundle_name else ""),
            "> %s" % T("Paste this file into the chat and attach the zip. User name, PC name, serials, MACs and public IPs "
                       "were removed. Gains marked 'estimated' come from literature; 'measured' ones come from this PC.",
                       "Cole este arquivo no chat e anexe o zip. Nome de usuário, nome do PC, números de série, MACs e IPs "
                       "públicos foram removidos. Ganhos 'estimados' vêm da literatura; 'medidos' vêm deste PC."), ""]

    def render(scale, drop):
        parts, truncs = list(head), []
        for sid, title, budget, protected, ref, lines in built:
            if sid in drop or not lines:
                continue
            b = budget if protected else max(200, int(budget * scale))
            fit, cut = _rep_fit(lines, b, ref, T)
            if cut:
                truncs.append({"section": sid, "lines_cut": cut, "full_data": ref})
            parts.append("## " + title)
            parts.extend(fit)
            parts.append("")
        return "\n".join(parts).rstrip() + "\n", truncs

    scale, drop = 1.0, set()
    text, truncs = render(scale, drop)
    while len(text) > REPORT_TARGET_CHARS and scale > 0.35:
        scale -= 0.1
        text, truncs = render(scale, drop)
    for sid in ("files", "tools", "python", "selftest", "stress", "machine", "open", "measure", "health", "thinks"):
        if len(text) <= REPORT_CAP_CHARS:
            break
        drop.add(sid)
        text, truncs = render(scale, drop)
        truncs.append({"section": sid, "dropped": True})
    if len(text) > REPORT_CAP_CHARS:
        note = "\n" + T("[cut at %d chars, see the JSON files]" % REPORT_CAP_CHARS, "[cortado em %d caracteres, veja os JSON]" % REPORT_CAP_CHARS) + "\n"
        text = text[:REPORT_CAP_CHARS - len(note)].rsplit("\n", 1)[0] + note
        truncs.append({"section": "all", "hard_cut": REPORT_CAP_CHARS})
    return _rep_no_dash(text), truncs


def report_summary():
    """Markdown text of RESUMO_PARA_CLAUDE.md for the UI 'copy' button (built fresh, no zip)."""
    text, _t = report_summary_md()
    return text


# ---- HTML ----------------------------------------------------------------------------------------------------------

def _rep_inline(s):
    s = html.escape(s, quote=True)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", s)


def _rep_md_to_html(md, title):
    body, in_table, in_list = [], False, False
    for raw in md.splitlines():
        line = raw.rstrip()
        if in_table and not line.startswith("|"):
            body.append("</tbody></table></div>")
            in_table = False
        if in_list and not line.lstrip().startswith("- "):
            body.append("</ul>")
            in_list = False
        if not line:
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
                continue
            if not in_table:
                body.append('<div class="tw"><table><thead><tr>%s</tr></thead><tbody>' % "".join("<th>%s</th>" % _rep_inline(c) for c in cells))
                in_table = True
            else:
                body.append("<tr>%s</tr>" % "".join("<td>%s</td>" % _rep_inline(c) for c in cells))
        elif line.startswith("# "):
            body.append("<h1>%s</h1>" % _rep_inline(line[2:]))
        elif line.startswith("## "):
            body.append("<h2>%s</h2>" % _rep_inline(line[3:]))
        elif line.startswith("> "):
            body.append('<p class="note">%s</p>' % _rep_inline(line[2:]))
        elif line.lstrip().startswith("- "):
            if not in_list:
                body.append("<ul>")
                in_list = True
            cls = ' class="sub"' if line.startswith("  ") else ""
            body.append("<li%s>%s</li>" % (cls, _rep_inline(line.lstrip()[2:])))
        else:
            body.append("<p>%s</p>" % _rep_inline(line))
    if in_table:
        body.append("</tbody></table></div>")
    if in_list:
        body.append("</ul>")
    css = (":root{--bg:#f6f7f9;--fg:#15181d;--mut:#5b6472;--card:#fff;--line:#dde1e7;--acc:#0a7cff}"
           "@media (prefers-color-scheme: dark){:root{--bg:#0f1115;--fg:#e8eaee;--mut:#9aa3b2;--card:#171a21;--line:#2a2f3a;--acc:#4da3ff}}"
           "body{background:var(--bg);color:var(--fg);font:14px/1.5 'Segoe UI',system-ui,sans-serif;margin:0;padding:16px}"
           "main{max-width:1100px;margin:0 auto}h1{font-size:22px;margin:8px 0}"
           "h2{font-size:16px;margin:22px 0 8px;padding-bottom:4px;border-bottom:1px solid var(--line);color:var(--acc)}"
           ".note{color:var(--mut);border-left:3px solid var(--acc);padding-left:10px}"
           ".tw{overflow-x:auto}table{border-collapse:collapse;width:100%;background:var(--card);font-size:13px}"
           "th,td{border:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}th{color:var(--mut)}"
           "ul{padding-left:20px;margin:6px 0}li.sub{margin-left:18px;color:var(--mut)}code{font-family:Consolas,monospace}")
    return ("<!doctype html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" "
            "content=\"width=device-width,initial-scale=1\"><title>%s</title><style>%s</style></head><body><main>%s"
            "</main></body></html>\n") % (html.escape(title), css, "\n".join(body))


# ---- bundle --------------------------------------------------------------------------------------------------------

def _rep_zip_name():
    base = "VOLT_relatorio_%s" % datetime.now().strftime("%Y%m%d_%H%M")
    name, n = base + ".zip", 1
    while os.path.exists(os.path.join(PATHS["reports"], name)):
        n += 1
        name = "%s_%d.zip" % (base, n)
    return name


def _rep_rotate():
    try:
        zips = sorted((n for n in os.listdir(PATHS["reports"]) if n.startswith("VOLT_relatorio_") and n.endswith(".zip")),
                      key=lambda n: os.path.getmtime(os.path.join(PATHS["reports"], n)))
    except OSError:
        return
    for n in zips[:-REPORT_KEEP]:
        try:
            os.remove(os.path.join(PATHS["reports"], n))
        except OSError:
            pass


def report_list():
    out = []
    try:
        for n in os.listdir(PATHS["reports"]):
            if n.startswith("VOLT_relatorio_") and n.endswith(".zip"):
                p = os.path.join(PATHS["reports"], n)
                out.append({"name": n, "bytes": os.path.getsize(p),
                            "when": datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%dT%H:%M:%S")})
    except OSError:
        pass
    out.sort(key=lambda r: r["when"], reverse=True)
    return {"reports": out, "folder": PATHS["reports"], "keep": REPORT_KEEP}


def report_build(job=None, trigger="manual"):
    """Job function: builds the zip. -> {path, name, bytes, summary_md, chars, files, truncations, trigger}."""
    with _REPORT_LOCK:
        job_progress(job, 5, L("Collecting data", "Coletando dados"))
        ctx = report_gather()
        ident = _rep_identity()
        name = _rep_zip_name()
        job_progress(job, 40, L("Writing the summary", "Escrevendo o resumo"))
        md, truncs = report_summary_md(ctx, bundle_name=name)
        lang = _rep_lang()
        cat = []
        for c in ctx["catalog"] or []:
            if isinstance(c, dict):
                cat.append({k: c.get(k) for k in ("id", "cat", "name", "param", "state", "applicable", "why_not", "risk",
                                                  "reboot", "auto_safe", "expected", "measured", "anticheat")})
        cleaner = {"clean_log": ctx["clean_log"], "uninstalls": ctx["uninstalls"]}
        last = (ctx["clean_log"] or [None])[-1] if ctx["clean_log"] else None
        if last:
            cleaner["last_status"] = last.get("items")
        data_files = [
            ("environment.json", ctx["env"]), ("hardware.json", ctx["hw"]), ("scan.json", ctx["scan"] or {}),
            ("catalog_state.json", cat), ("journal.json", {"entries": ctx["journal"], "counts": ctx["journal_counts"]}),
            ("runs.json", ctx["runs"] or []), ("ab_results.json", ctx["ab"] or []), ("stress.json", ctx["stress"] or []),
            ("selftest.json", ctx["selftest"] or {}), ("tools.json", ctx["tools"] or []), ("cleaner.json", cleaner),
            ("errors.json", ctx["errors"] or []), ("plan.json", ctx["plan"] or []),
        ]
        job_progress(job, 60, L("Anonymizing and packing", "Anonimizando e compactando"))
        blobs = [("RESUMO_PARA_CLAUDE.md", md.encode("utf-8")),
                 ("relatorio.html", _rep_no_dash(_rep_md_to_html(md, "VOLT %s" % name)).encode("utf-8")),
                 ("LEIA-ME.txt", ("Relatorio do VOLT %s para mandar ao Claude: cole RESUMO_PARA_CLAUDE.md no chat e anexe "
                                  "este zip. Nome de usuario, nome do PC, numeros de serie, MACs e IPs publicos foram removidos.\r\n"
                                  "VOLT %s report for Claude: paste RESUMO_PARA_CLAUDE.md into the chat and attach this zip. "
                                  "User name, PC name, serials, MACs and public IPs were removed.\r\n" % (APP_VERSION, APP_VERSION)).encode("utf-8"))]
        for fname, obj in data_files:
            try:
                txt = json.dumps(_rep_redact_obj(obj, ident), ensure_ascii=False, indent=1, default=str)
            except Exception as e:
                log_exc("report json %s" % fname)
                txt = json.dumps({"error": str(e)})
            blobs.append((fname, txt.encode("utf-8")))
        logtxt = "\n".join(_rep_redact_text(l, ident) for l in ctx["log"]) + "\n"
        blobs.append(("volt.log", logtxt.encode("utf-8")))
        manifest = {"schema_version": "3.0", "volt_version": APP_VERSION, "created": now_iso(), "trigger": trigger,
                    "lang": lang, "demo": DEMO, "dry": DRY_RUN, "summary_chars": len(md),
                    "summary_target": REPORT_TARGET_CHARS, "summary_cap": REPORT_CAP_CHARS, "truncations": truncs,
                    "redaction": ["C:\\Users\\<name> -> <user> (plain, JSON-escaped, forward slash)",
                                  "user name -> <user> (%d)" % ident["n_users"], "PC name -> <pc> (%d)" % ident["n_pcs"],
                                  "MAC, SID, e-mail, public IP, serial/uuid/ssid keys removed"],
                    "jobs_running": [{k: j.get(k) for k in ("id", "kind", "status", "title", "pct")}
                                     for j in (ctx["jobs"] or []) if j.get("status") in ("queued", "running")],
                    "gather_errors": ctx["gather_errors"], "log_lines": len(ctx["log"]),
                    "files": [{"name": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in blobs]}
        blobs.append(("manifest.json", json.dumps(_rep_redact_obj(manifest, ident), ensure_ascii=False, indent=1,
                                                  default=str).encode("utf-8")))
        os.makedirs(PATHS["reports"], exist_ok=True)
        path = os.path.join(PATHS["reports"], name)
        tmp = path + ".tmp"
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for n, b in blobs:
                z.writestr(n, b)
        os.replace(tmp, path)
        try:
            with open(REPORT_LATEST_MD, "w", encoding="utf-8") as f:
                f.write(md)
        except OSError:
            pass
        _rep_rotate()
        size = os.path.getsize(path)
        log("report bundle %s (%s, summary %d chars, %d truncations)" % (name, fmt_bytes(size), len(md), len(truncs)))
        job_progress(job, 100, Lf(L("Report ready: %s", "Relatório pronto: %s"), name))
        res = {"path": path, "name": name, "bytes": size, "summary_md": md, "chars": len(md),
               "files": [n for n, _b in blobs], "truncations": truncs, "trigger": trigger, "folder": PATHS["reports"]}
        try:
            emit("report", {k: res[k] for k in ("path", "name", "bytes", "chars")})
        except Exception:
            pass
        return res


def report_cli():
    """--report entry point (90_cli): builds the bundle in this thread, prints the zip path last, returns it."""
    res = run_job_sync(report_build, trigger="cli")
    try:
        print("RESUMO: %s" % REPORT_LATEST_MD)
        print(res["path"])
    except Exception:
        pass
    return res["path"]


# ---- routes ------------------------------------------------------------------------------------------------------

@route("POST", "/api/report")
def api_report_build(req):
    trig = str((getattr(req, "body", None) or {}).get("trigger") or "manual")
    if trig not in ("manual", "auto", "selftest", "apply"):
        trig = "manual"
    return job_submit("report", L("Report for Claude", "Relatório para o Claude"), report_build, trigger=trig, exclusive=False)


@route("GET", "/api/report/summary")
def api_report_summary(req):
    text = report_summary()
    return {"text": text, "chars": len(text), "when": now_iso(), "cap": REPORT_CAP_CHARS}


@route("GET", "/api/report/list")
def api_report_list(req):
    return report_list()


