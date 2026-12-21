# ===========================================================================
# MODULE 45_bench.py
# ===========================================================================
# -*- coding: utf-8 -*-
# 45_bench.py  |  measurement engine: frametime parsing + statistics, PresentMon capture, run store, synthetic quick
# test, Tune Lab A/B (steady load or game capture, ABBA, A/A noise, bootstrap CI, honest verdicts).
#
# Binding rules (DECISIONS 3 + 7): main "1% low" = average of the slowest 1% of frames; percentile and time-integral
# variants are reported and labeled; 0.1% low only with >= 10 tail frames; the RUN is the unit of an A/B, never the
# frame; below the measured noise the verdict says so ("abaixo do ruido deste teste"); no synthetic TOTAL score.
#
# Public (other modules may call): bench_parse_file, bench_frame_metrics, bench_bootstrap_ci, bench_verdict,
#   bench_runs_needed, bench_cv, bench_presentmon_cmd, bench_capture(job,...), bench_synthetic(job,...),
#   lab_ab(job, target, ...), bench_runs_list, bench_run_get, bench_run_save, bench_run_delete, bench_compare,
#   bench_import, bench_import_roots, bench_importable, bench_ab_results, bench_conditions, bench_processes,
#   bench_last_noise.
# Optional hook (50_stress may define it): stress_ab_measure(job, seconds) -> {"value", "metric": L, "unit"}
#   used by the "combo" (CPU+GPU) Tune Lab workload; without it the lab falls back to the CPU load and says so.

BENCH_RUNS_FILE = os.path.join(PATHS["runs"], "runs.json")
BENCH_AB_FILE = os.path.join(PATHS["runs"], "ab_results.json")
BENCH_SERIES_DIR = os.path.join(PATHS["runs"], "series")
BENCH_RAW_DIR = os.path.join(PATHS["runs"], "raw")
BENCH_INBOX_DIR = os.path.join(PATHS["runs"], "importar")
BENCH_MAX_RUNS = 500
_BENCH_LOCK = threading.RLock()
_BENCH_CONTINUE = {}          # job id -> threading.Event (Tune Lab game mode: "Continuar" button)

# Column aliases (lower-case header names). First match wins.
BENCH_COLS = {
    "ft": ["msbetweenpresents", "frametime", "ms between presents"],
    "disp": ["msbetweendisplaychange", "displayedtime"],
    "cpubusy": ["mscpubusy", "cpubusy"],
    "cpuwait": ["mscpuwait", "cpuwait"],
    "gpubusy": ["msgpubusy", "gpubusy"],
    "time_s": ["timeinseconds"],
    "time_ms": ["timeinms", "cpustarttimeinms", "cpustarttime"],
    "app": ["application"],
    "pid": ["processid"],
    "sc": ["swapchainaddress"],
    "mode": ["presentmode"],
    "sync": ["syncinterval"],
    "tearing": ["allowstearing"],
    "hybrid": ["hybridpresent"],
    "runtime": ["presentruntime", "runtime"],
    "dropped": ["dropped"],
}
BENCH_LATENCY_COLS = [
    ("input_to_photon_ms", ["msallinputtophotonlatency", "allinputtophotonlatency"]),
    ("click_to_photon_ms", ["msclicktophotonlatency", "clicktophotonlatency"]),
    ("pc_latency_ms", ["mspclatency", "pclatency"]),
    ("instrumented_latency_ms", ["msinstrumentedlatency", "instrumentedlatency"]),
    ("render_present_latency_ms", ["msrenderpresentlatency"]),
    ("until_displayed_ms", ["msuntildisplayed", "displaylatency"]),
]
BENCH_SYSTEM_APPS = ("dwm.exe", "<unknown>", "<error>", "explorer.exe", "textinputhost.exe")
# PresentMon PresentMode enum order (CapFrameX stores the integer code)
BENCH_CX_MODES = ["Unknown", "Hardware: Legacy Flip", "Hardware: Legacy Copy to front buffer", "Hardware: Independent Flip",
                  "Composed: Flip", "Composed: Copy with GPU GDI", "Composed: Copy with CPU GDI",
                  "Composed: Composition Atlas", "Hardware Composed: Independent Flip"]

BENCH_LABELS = {
    "p1_low": L("1% low (average of the slowest 1% of frames; FrameView and reviewer convention)",
                "1% low (média do 1% de quadros mais lentos; convenção do FrameView e dos reviews)"),
    "p1_low_pct": L("1% low, percentile (1000 / 99th percentile frametime; PresentMon and CapFrameX 'P1')",
                    "1% low, percentil (1000 / percentil 99 do frametime; 'P1' do PresentMon e CapFrameX)"),
    "p1_low_int": L("1% low, time integral (MSI Afterburner / CapFrameX '1% low')",
                    "1% low, integral de tempo (MSI Afterburner / '1% low' do CapFrameX)"),
    "stutter_pct": L("Stutter time: share of time in frames longer than 2x the median of the 30 frames around them and 4 ms above it",
                     "Tempo de travadas: parcela do tempo em quadros com mais de 2x a mediana dos 30 quadros ao redor e 4 ms acima dela"),
    "memory": L("copy throughput in Python, not RAM bandwidth", "cópia em Python, não é banda da RAM"),
}


# ---------------------------------------------------------------------------
# Small helpers (bilingual numbers: PT-BR uses a decimal comma)
# ---------------------------------------------------------------------------

def _bench_fmtn(v, nd=1):
    if v is None:
        return ("n/a", "n/d")
    try:
        s = ("%." + str(int(nd)) + "f") % float(v)
    except (TypeError, ValueError):
        return (str(v), str(v))
    return (s, s.replace(".", ","))


def _bench_Lv(en, pt, *vals):
    """L() with values: floats -> 1 decimal, (value, nd) tuples -> nd decimals, L dicts -> per language."""
    ev, pv = [], []
    for v in vals:
        if isinstance(v, bool) or isinstance(v, int):
            e = p = str(v)
        elif isinstance(v, float):
            e, p = _bench_fmtn(v, 1)
        elif isinstance(v, tuple) and len(v) == 2:
            e, p = _bench_fmtn(v[0], v[1])
        elif isinstance(v, dict) and "en" in v:
            e, p = v.get("en", ""), v.get("pt", v.get("en", ""))
        else:
            e = p = str(v)
        ev.append(e)
        pv.append(p)
    try:
        return L(en % tuple(ev), pt % tuple(pv))
    except (TypeError, ValueError):
        return L(en, pt)


def _bench_num(s):
    """Cell -> float or None. Handles NA, blanks and PT-BR decimal commas."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    try:
        return float(s)
    except (TypeError, ValueError):
        pass
    t = str(s).strip().strip('"')
    if not t or t.upper() in ("NA", "N/A", "NAN", "-", "NULL", "NONE"):
        return None
    return safe_float(t, None)


def _bench_pct(sorted_vals, p):
    """Linear interpolation, h = p*(n-1) (numpy default, PresentMon DynamicStat). p in 0..1."""
    n = len(sorted_vals)
    if n == 0:
        return None
    h = (n - 1) * p
    lo = int(math.floor(h))
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (h - lo)


def _bench_r(v, nd=2):
    return None if v is None else round(float(v), nd)


def _bench_mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def _bench_id(prefix="r"):
    return "%s%s_%s" % (prefix, ts_compact(), uuid.uuid4().hex[:4])


def _bench_safe_name(s):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s or "x"))[:40] or "x"


# ---------------------------------------------------------------------------
# Frametime file parsing: PresentMon 1.x / 2.0 / 2.1-2.3 / 2.4+, FrameView CSV, CapFrameX JSON, FRAPS/RTSS cumulative,
# BOM, NA, Excel PT-BR resaves (; and decimal comma), multiple swap chains split (dominant kept, others reported)
# ---------------------------------------------------------------------------

def _bench_schema(cols):
    c = set(cols)
    if "msbetweenpresents" in c:
        if any(x.startswith("gpu0") or x in ("render queue depth", "battery percentage", "resolution") for x in c):
            return "frameview"
        if "timeinseconds" in c:
            return "presentmon-1.x"
        if c & {"cpustarttimeinms", "msbetweenappstart", "mscpubusy", "timeinms", "timeinqpc", "msgpubusy"}:
            return "presentmon-2.4+"
        return "presentmon-like"
    if "frametime" in c:
        return "presentmon-2.1-2.3"
    if "cpubusy" in c and "cpuwait" in c:
        return "presentmon-2.0"
    return "unknown"


def _bench_err(en, pt, **extra):
    d = {"ok": False, "schema": extra.pop("schema", "unknown"), "error": L(en, pt), "traces": []}
    d.update(extra)
    return d


def _bench_mode_of(vals):
    vals = [str(v).strip() for v in vals if v not in (None, "") and str(v).strip().upper() != "NA"]
    if not vals:
        return None
    cnt = collections.Counter(vals)
    return cnt.most_common(1)[0][0]


def bench_parse_file(path, app=None, pid=None):
    """Parse one frametime file. Returns {ok, schema, error:L|None, traces:[trace], swapchains, other_groups, rows,
    header, notes:[L]}. A trace: {frametimes, display, cpubusy, gpubusy, latency:{}, app, pid, swapchain, present_col,
    display_col, presentmode, syncinterval, allowstearing, hybrid_pct, runtime, dropped, not_displayed, time_span_s,
    unit_ok}."""
    try:
        size = os.path.getsize(path)
        if size > 300 * 1024 * 1024:
            return _bench_err("File too large (over 300 MB).", "Arquivo grande demais (mais de 300 MB).")
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return _bench_err("Could not read the file: %s" % e, "Não consegui ler o arquivo: %s" % e)
    text = None
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" or "\x00" not in text[:200]:
                break
        except UnicodeDecodeError:
            text = None
    if text is None:
        text = raw.decode("latin-1", errors="replace")
    head = text.lstrip()[:400]
    if path.lower().endswith(".hml") or "hardware monitoring log" in head.lower():
        return _bench_err("This is an MSI Afterburner sensor log (one line per second), not per-frame data. "
                          "Capture frametimes with PresentMon or CapFrameX.",
                          "Isto é um log de sensores do MSI Afterburner (uma linha por segundo), não dados por quadro. "
                          "Capture os frametimes com PresentMon ou CapFrameX.", schema="afterburner-hml")
    if head[:1] in ("{", "["):
        try:
            obj = json.loads(text)
        except ValueError as e:
            return _bench_err("Broken JSON: %s" % e, "JSON corrompido: %s" % e, schema="json")
        return _bench_from_json(obj)
    return _bench_from_csv(text, app=app, pid=pid)


def _bench_from_csv(text, app=None, pid=None):
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "//"))]
    if not lines:
        return _bench_err("Empty file.", "Arquivo vazio.")
    delim = None
    if lines[0].lower().startswith("sep=") and len(lines[0].strip()) >= 5:
        delim = lines[0].strip()[4]
        lines = lines[1:]
    if not lines:
        return _bench_err("Empty file.", "Arquivo vazio.")
    if delim is None:
        h = lines[0]
        counts = {";": h.count(";"), ",": h.count(","), "\t": h.count("\t")}
        delim = max(counts, key=lambda k: counts[k])
        if counts[delim] == 0:
            delim = ","
    try:
        rows = list(csv.reader(lines, delimiter=delim))
    except csv.Error as e:
        return _bench_err("CSV error: %s" % e, "Erro no CSV: %s" % e)
    hdr = [(h or "").strip().strip('"').lstrip("﻿").strip().lower() for h in rows[0]]
    idx = {}
    for key, aliases in BENCH_COLS.items():
        idx[key] = next((hdr.index(a) for a in aliases if a in hdr), None)
    schema = _bench_schema(hdr)
    body = rows[1:]

    def cell(r, k):
        i = idx.get(k) if isinstance(k, str) else k
        return r[i] if i is not None and i < len(r) else None

    # FRAPS / RTSS style "Frame, Time (ms)" with cumulative timestamps
    cumulative = False
    if idx["ft"] is None and not (idx["cpubusy"] is not None and idx["cpuwait"] is not None):
        tcol = next((i for i, h in enumerate(hdr) if h in ("time (ms)", "time(ms)", "time ms")), None)
        if tcol is not None and any(h in ("frame", "frames", "frame #") for h in hdr):
            cumulative = True
            schema = "fraps-rtss-cumulative"
            idx["ft"] = tcol
        else:
            return _bench_err("No frametime column found (expected MsBetweenPresents, FrameTime or CPUBusy+CPUWait).",
                              "Nenhuma coluna de frametime encontrada (esperava MsBetweenPresents, FrameTime ou CPUBusy+CPUWait).",
                              schema=schema, header=rows[0][:14])
    groups = collections.OrderedDict()
    for r in body:
        if not r or all(not (c or "").strip() for c in r):
            continue
        key = (str(cell(r, "app") or "").strip(), str(cell(r, "pid") or "").strip(), str(cell(r, "sc") or "").strip())
        groups.setdefault(key, []).append(r)
    if not groups:
        return _bench_err("The file has a header but no frames.", "O arquivo tem cabeçalho mas nenhum quadro.", schema=schema)
    cands = list(groups.items())
    if pid is not None:
        sel = [kv for kv in cands if kv[0][1] == str(pid)]
        cands = sel or cands
    if app:
        sel = [kv for kv in cands if kv[0][0].lower() == str(app).lower()]
        cands = sel or cands
    non_sys = [kv for kv in cands if kv[0][0].lower() not in BENCH_SYSTEM_APPS]
    cands = non_sys or cands
    key, best = max(cands, key=lambda kv: len(kv[1]))
    other = [{"app": k[0], "pid": k[1], "swapchain": k[2], "frames": len(v)} for k, v in groups.items() if k != key]

    def col(k):
        if idx.get(k) is None:
            return None
        return [_bench_num(cell(r, k)) for r in best]

    notes = []
    if cumulative:
        ts = [x for x in col("ft") if x is not None]
        ft = [b - a for a, b in zip(ts, ts[1:])]
        present_col = "time (ms) cumulative"
    elif idx["ft"] is not None:
        ft = col("ft")
        present_col = hdr[idx["ft"]]
    else:
        cb, cw = col("cpubusy"), col("cpuwait")
        ft = [(a + b) if a is not None and b is not None else None for a, b in zip(cb, cw)]
        present_col = "cpubusy+cpuwait"
        notes.append(L("PresentMon 2.0 file: frame time computed as CPUBusy + CPUWait.",
                       "Arquivo do PresentMon 2.0: tempo de quadro calculado como CPUBusy + CPUWait."))
    disp = col("disp")
    tr = {"frametimes": [x for x in ft if x is not None and x > 0], "present_col": present_col,
          "display": [x for x in disp if x is not None and x > 0] if disp else None,
          "display_col": hdr[idx["disp"]] if idx["disp"] is not None else None,
          "app": key[0] or None, "pid": safe_int(key[1]) if key[1] else None, "swapchain": key[2] or None,
          "latency": {}}
    # keep busy columns aligned with the frametimes we kept
    if not cumulative:
        keep = [i for i, x in enumerate(ft) if x is not None and x > 0]
        for k in ("cpubusy", "gpubusy"):
            v = col(k)
            tr[k] = [v[i] for i in keep] if v else None
    for name, aliases in BENCH_LATENCY_COLS:
        j = next((hdr.index(a) for a in aliases if a in hdr), None)
        if j is not None:
            vals = [_bench_num(r[j]) if j < len(r) else None for r in best]
            vals = [v for v in vals if v is not None and v >= 0]
            if vals:
                tr["latency"][name] = vals
    tr["presentmode"] = _bench_mode_of(cell(r, "mode") for r in best) if idx["mode"] is not None else None
    tr["syncinterval"] = _bench_mode_of(cell(r, "sync") for r in best) if idx["sync"] is not None else None
    tr["allowstearing"] = _bench_mode_of(cell(r, "tearing") for r in best) if idx["tearing"] is not None else None
    tr["runtime"] = _bench_mode_of(cell(r, "runtime") for r in best) if idx["runtime"] is not None else None
    if idx["hybrid"] is not None:
        hv = [_bench_num(cell(r, "hybrid")) for r in best]
        hv = [v for v in hv if v is not None]
        tr["hybrid_pct"] = round(100.0 * sum(1 for v in hv if v >= 1) / len(hv), 1) if hv else None
    else:
        tr["hybrid_pct"] = None
    if idx["dropped"] is not None:
        tr["dropped"] = sum(1 for r in best if str(cell(r, "dropped") or "").strip().lower() in ("1", "true"))
    else:
        tr["dropped"] = None
    tr["not_displayed"] = (sum(1 for v in disp if v is None) if disp else None)
    # unit sanity: frametime sum vs time column span
    span = None
    if idx["time_s"] is not None:
        tv = [x for x in col("time_s") if x is not None]
        span = (tv[-1] - tv[0]) if len(tv) > 1 else None
    elif idx["time_ms"] is not None:
        tv = [x for x in col("time_ms") if x is not None]
        span = (tv[-1] - tv[0]) / 1000.0 if len(tv) > 1 else None
    tr["time_span_s"] = _bench_r(span, 3)
    ssum = sum(tr["frametimes"]) / 1000.0 if tr["frametimes"] else 0.0
    tr["unit_ok"] = None if not span or span <= 0 else bool(0.8 <= ssum / span <= 1.25)
    if tr["unit_ok"] is False:
        notes.append(_bench_Lv("Warning: the sum of frame times (%s s) does not match the file's time span (%s s). "
                               "Check that the file was not edited.",
                               "Atenção: a soma dos tempos de quadro (%s s) não bate com a duração do arquivo (%s s). "
                               "Confira se o arquivo não foi editado.", ssum, float(span)))
    if other:
        notes.append(_bench_Lv("The file has %s other swap chains/processes (%s frames); kept the main one: %s.",
                               "O arquivo tem %s outras swap chains/processos (%s quadros); fiquei com a principal: %s.",
                               len(other), sum(o["frames"] for o in other), key[0] or "?"))
    pm = str(tr["presentmode"] or "")
    if pm.lower().startswith("composed"):
        notes.append(L("PresentMode is '%s': Windows (DWM) is composing the image, which adds latency. Fullscreen or "
                       "'Hardware: Independent Flip' is the fast path." % pm,
                       "PresentMode é '%s': o Windows (DWM) está compondo a imagem, o que soma latência. Tela cheia ou "
                       "'Hardware: Independent Flip' é o caminho rápido." % pm))
    if tr["hybrid_pct"]:
        notes.append(_bench_Lv("%s%% of frames were copied between GPUs (hybrid present): the screen is on the Intel GPU.",
                               "%s%% dos quadros foram copiados entre GPUs (hybrid present): a tela está na GPU Intel.",
                               tr["hybrid_pct"]))
    if not tr["frametimes"]:
        return _bench_err("No valid frames in the file.", "Nenhum quadro válido no arquivo.", schema=schema)
    return {"ok": True, "schema": schema, "tool": schema.split("-")[0], "error": None, "traces": [tr],
            "swapchains": len(groups), "other_groups": other[:10], "rows": len(body), "header": rows[0][:14],
            "notes": notes, "decimal_comma": delim == ";"}


def _bench_find_ci(d, name):
    for k, v in (d or {}).items():
        if str(k).lower() == name.lower():
            return v
    return None


def _bench_json_walk(obj, out, depth=0):
    """Fallback for unknown JSON: collect every list stored under a 'MsBetweenPresents' key."""
    if depth > 8:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() == "msbetweenpresents" and isinstance(v, list):
                out.append({"CaptureData": obj})
            else:
                _bench_json_walk(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:200]:
            _bench_json_walk(v, out, depth + 1)


def _bench_from_json(obj):
    info = (_bench_find_ci(obj, "Info") if isinstance(obj, dict) else None) or {}
    runs = _bench_find_ci(obj, "Runs") if isinstance(obj, dict) else None
    schema = "capframex-json"
    if not isinstance(runs, list) or not runs:
        runs = []
        _bench_json_walk(obj, runs)
        schema = "json-frametimes"
    traces = []
    for r in runs:
        cd = _bench_find_ci(r, "CaptureData") if isinstance(r, dict) else None
        if not isinstance(cd, dict):
            continue
        pres = [_bench_num(x) for x in (_bench_find_ci(cd, "MsBetweenPresents") or [])]
        pres = [x for x in pres if x is not None and x > 0]
        if not pres:
            continue
        disp = [_bench_num(x) for x in (_bench_find_ci(cd, "MsBetweenDisplayChange") or [])]
        disp = [x for x in disp if x is not None and x > 0]
        modes = _bench_find_ci(cd, "PresentMode") or []
        mode = None
        if modes:
            code = collections.Counter(modes).most_common(1)[0][0]
            ci = safe_int(code)
            if ci is not None and 0 <= ci < len(BENCH_CX_MODES):
                mode = "%s (CapFrameX code %d)" % (BENCH_CX_MODES[ci], ci)
            else:
                mode = str(code)
        dropped = _bench_find_ci(cd, "Dropped") or []
        lat = {}
        pcl = [_bench_num(x) for x in (_bench_find_ci(cd, "PcLatency") or [])]
        pcl = [x for x in pcl if x is not None and x > 0]
        if pcl:
            lat["pc_latency_ms"] = pcl
        tsec = [_bench_num(x) for x in (_bench_find_ci(cd, "TimeInSeconds") or [])]
        tsec = [x for x in tsec if x is not None]
        span = (tsec[-1] - tsec[0]) if len(tsec) > 1 else None
        traces.append({"frametimes": pres, "present_col": "MsBetweenPresents", "display": disp or None,
                       "display_col": "MsBetweenDisplayChange" if disp else None, "cpubusy": None, "gpubusy": None,
                       "latency": lat, "app": info.get("ProcessName") or info.get("GameName"), "pid": None,
                       "swapchain": None, "presentmode": mode, "syncinterval": None, "allowstearing": None,
                       "hybrid_pct": None, "runtime": r.get("PresentMonRuntime") if isinstance(r, dict) else None,
                       "dropped": sum(1 for d in dropped if d is True or str(d).lower() in ("1", "true")),
                       "not_displayed": None, "time_span_s": _bench_r(span, 3),
                       "unit_ok": None if not span else bool(0.8 <= sum(pres) / 1000.0 / span <= 1.25)})
    if not traces:
        return _bench_err("JSON without frametimes (no MsBetweenPresents list).",
                          "JSON sem frametimes (nenhuma lista MsBetweenPresents).", schema=schema)
    game = info.get("GameName") or info.get("ProcessName")
    notes = []
    if len(traces) > 1:
        notes.append(_bench_Lv("CapFrameX file with %s runs: each becomes its own run in VOLT.",
                               "Arquivo do CapFrameX com %s execuções: cada uma vira uma execução no VOLT.", len(traces)))
    return {"ok": True, "schema": schema, "tool": "capframex", "error": None, "traces": traces, "swapchains": 1,
            "other_groups": [], "rows": sum(len(t["frametimes"]) for t in traces), "header": [], "notes": notes,
            "game": game, "info": {k: info.get(k) for k in ("AppVersion", "GameName", "ProcessName", "CreationDate", "GPU",
                                                              "GPUDriverVersion", "Processor", "Comment", "HAGS",
                                                              "PresentationMode", "ResolutionInfo") if k in info}}


# ---------------------------------------------------------------------------
# Frame metrics (all 1% low conventions, labeled; local-rule stutter; gating of 0.1% low)
# ---------------------------------------------------------------------------

def _bench_low_average(desc, frac):
    k = max(1, int(math.ceil(len(desc) * frac)))
    worst = desc[:k]
    return 1000.0 / (sum(worst) / len(worst))


def _bench_low_integral(desc, frac):
    total = sum(desc)
    target = total * frac
    acc = 0.0
    for v in desc:
        acc += v
        if acc >= target:
            return 1000.0 / v
    return 1000.0 / desc[-1]


def _bench_stutter_local(ft, half=15, factor=2.0, min_extra_ms=4.0):
    """Local rule: a frame is a stutter when it is longer than factor x the median of the frames around it
    (centered window of 2*half+1 frames, itself included) AND at least min_extra_ms above that median.
    Returns (count, stutter_time_ms). A scene change (300 -> 110 fps) is not called stutter; isolated spikes are."""
    import bisect
    n = len(ft)
    if n < 2 * half + 1:
        return 0, 0.0
    win = sorted(ft[0:half + 1])
    count = 0
    st_time = 0.0
    for i in range(n):
        if i > 0:
            j = i + half
            if j < n:
                bisect.insort(win, ft[j])
            k = i - half - 1
            if k >= 0:
                del win[bisect.bisect_left(win, ft[k])]
        m = len(win)
        med = win[m // 2] if m % 2 else 0.5 * (win[m // 2 - 1] + win[m // 2])
        v = ft[i]
        if v > factor * med and v > med + min_extra_ms:
            count += 1
            st_time += v
    return count, st_time


def bench_frame_metrics(ft, trim_s=0.0, gpubusy=None, display=None):
    """Run metrics from frame times in ms. Keys follow ARCHITECTURE section 5. p1_low is the MAIN 1% low
    (average of the slowest 1%) and equals p1_low_avg; p1_low_pct (percentile) and p1_low_int (time integral) are the
    other conventions. 0.1% values are None unless the run has at least 10 frames in the 0.1% tail (n >= 10000)."""
    pairs = []
    gb = gpubusy if gpubusy and len(gpubusy) == len(ft or []) else None
    for i, v in enumerate(ft or []):
        if v is not None and v > 0:
            pairs.append((float(v), gb[i] if gb else None))
    if trim_s and pairs:
        acc, cut = 0.0, 0
        while cut < len(pairs) and acc < trim_s * 1000.0:
            acc += pairs[cut][0]
            cut += 1
        if len(pairs) - cut >= 50:
            pairs = pairs[cut:]
    n = len(pairs)
    if n < 50:
        return {"ok": False, "n_frames": n, "error": L("Too few frames to compute statistics (need at least 50).",
                                                        "Poucos quadros para calcular estatísticas (precisa de pelo menos 50).")}
    f = [p[0] for p in pairs]
    total = sum(f)
    asc = sorted(f)
    desc = asc[::-1]
    avg = 1000.0 * n / total
    p50, p95, p99, p999 = (_bench_pct(asc, q) for q in (0.5, 0.95, 0.99, 0.999))
    have1 = n >= 100
    have01 = n >= 10000
    p1_avg = _bench_low_average(desc, 0.01) if have1 else None
    st_count, st_time = _bench_stutter_local(f)
    deltas = sorted(abs(b - a) for a, b in zip(f, f[1:]))
    m = {
        "ok": True, "avg_fps": _bench_r(avg), "n_frames": n, "seconds": _bench_r(total / 1000.0, 2),
        "p1_low": _bench_r(p1_avg), "p1_low_avg": _bench_r(p1_avg),
        "p1_low_pct": _bench_r(1000.0 / p99) if have1 else None,
        "p1_low_int": _bench_r(_bench_low_integral(desc, 0.01)) if have1 else None,
        "p01_low": _bench_r(_bench_low_average(desc, 0.001)) if have01 else None,
        "p01_low_avg": _bench_r(_bench_low_average(desc, 0.001)) if have01 else None,
        "p01_low_pct": _bench_r(1000.0 / p999) if have01 else None,
        "p01_low_int": _bench_r(_bench_low_integral(desc, 0.001)) if have01 else None,
        "frametime_ms": {"p50": _bench_r(p50, 3), "p95": _bench_r(p95, 3), "p99": _bench_r(p99, 3),
                         "p999": _bench_r(p999, 3), "max": _bench_r(asc[-1], 3)},
        "stutter_pct": _bench_r(100.0 * st_time / total, 3), "stutter_count": st_count,
        "stutter_per_min": _bench_r(st_count / (total / 60000.0), 2),
        "hitches_50ms": sum(1 for v in f if v >= 50.0),
        "delta_p99_ms": _bench_r(_bench_pct(deltas, 0.99), 3) if deltas else None,
        "consistency_pct": _bench_r(100.0 * p1_avg / avg, 1) if p1_avg else None,
        "p1_reliable": n >= 1000, "p01_available": have01,
        "tail_frames_1pct": int(math.ceil(n * 0.01)), "tail_frames_01pct": int(math.ceil(n * 0.001)),
        "main_low": "avg",
    }
    if any(p[1] is not None for p in pairs):
        valid = [(a, b) for a, b in pairs if b is not None]
        m["gpu_bound_pct"] = _bench_r(100.0 * sum(1 for a, b in valid if b >= 0.9 * a) / len(valid), 1) if valid else None
    else:
        m["gpu_bound_pct"] = None
    dv = [v for v in (display or []) if v is not None and v > 0]
    m["displayed_fps"] = _bench_r(1000.0 * len(dv) / sum(dv)) if len(dv) >= 50 else None
    return m


def _bench_latency_summary(lat):
    out = {}
    for k, vals in (lat or {}).items():
        s = sorted(vals)
        if s:
            out[k] = {"p50": _bench_r(_bench_pct(s, 0.5), 2), "p95": _bench_r(_bench_pct(s, 0.95), 2), "n": len(s)}
    return out


def _bench_series(ft, max_points=3000):
    """Downsampled [t_s, ms] for charts; each bucket keeps its slowest frame so spikes stay visible."""
    out = []
    n = len(ft)
    if not n:
        return out
    step = max(1, int(math.ceil(n / float(max_points))))
    t = 0.0
    for i in range(0, n, step):
        chunk = ft[i:i + step]
        out.append([round(t / 1000.0, 3), round(max(chunk), 3)])
        t += sum(chunk)
    return out


# ---------------------------------------------------------------------------
# Run-level statistics (the run is the unit)
# ---------------------------------------------------------------------------

_BENCH_T975 = [(1, 12.706), (2, 4.303), (3, 3.182), (4, 2.776), (5, 2.571), (6, 2.447), (7, 2.365), (8, 2.306),
               (9, 2.262), (10, 2.228), (12, 2.179), (15, 2.131), (20, 2.086), (25, 2.060), (30, 2.042), (40, 2.021),
               (60, 2.000), (120, 1.980), (100000, 1.960)]
_BENCH_T80 = [(1, 1.376), (2, 1.061), (3, 0.978), (4, 0.941), (5, 0.920), (6, 0.906), (7, 0.896), (8, 0.889),
              (9, 0.883), (10, 0.879), (12, 0.873), (15, 0.866), (20, 0.860), (25, 0.856), (30, 0.854), (40, 0.851),
              (60, 0.848), (120, 0.845), (100000, 0.842)]


def _bench_tq(table, df):
    df = max(1, df)
    prev = table[0]
    for d, v in table:
        if df == d:
            return v
        if df < d:
            # linear interpolation in 1/df (accurate enough for sample-size planning)
            x0, y0 = 1.0 / prev[0], prev[1]
            x1, y1 = 1.0 / d, v
            x = 1.0 / df
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 != x0 else v
        prev = (d, v)
    return table[-1][1]


def bench_runs_needed(cv_pct, effect_pct=2.0, max_n=500):
    """Runs per arm (independent A and B) to detect effect_pct with alpha .05 two-sided and power .80, t-corrected.
    Reproduces S6's table: CV 1% -> 6, 2% -> 17, 3% -> 37 runs per arm for a 2% effect."""
    try:
        cv = max(1e-6, float(cv_pct))
        eff = max(1e-6, abs(float(effect_pct)))
    except (TypeError, ValueError):
        return None
    for n in range(2, max_n + 1):
        df = 2 * n - 2
        need = 2.0 * ((_bench_tq(_BENCH_T975, df) + _bench_tq(_BENCH_T80, df)) * cv / eff) ** 2
        if n >= need:
            return n
    return max_n


def bench_cv(values):
    vals = [float(v) for v in values if v is not None]
    if len(vals) < 2:
        return None
    m = sum(vals) / len(vals)
    if m == 0:
        return None
    return 100.0 * statistics.stdev(vals) / abs(m)


def bench_bootstrap_ci(a, b, reps=5000, seed=1, alpha=0.05):
    """Percent difference of means (B vs A) with a percentile bootstrap CI over RUNS (independent resampling)."""
    a = [float(x) for x in a if x is not None]
    b = [float(x) for x in b if x is not None]
    if len(a) < 2 or len(b) < 2:
        return None, None, None
    rng = random.Random(seed)
    ma = sum(a) / len(a)
    mb = sum(b) / len(b)
    if ma == 0:
        return None, None, None
    est = 100.0 * (mb / ma - 1.0)
    na, nb = len(a), len(b)
    sims = []
    for _ in range(reps):
        sa = 0.0
        for _i in range(na):
            sa += a[int(rng.random() * na)]
        sb = 0.0
        for _i in range(nb):
            sb += b[int(rng.random() * nb)]
        if sa:
            sims.append(100.0 * ((sb / nb) / (sa / na) - 1.0))
    sims.sort()
    lo = sims[int(len(sims) * alpha / 2)]
    hi = sims[max(0, int(len(sims) * (1 - alpha / 2)) - 1)]
    return est, lo, hi


def bench_verdict(est, lo, hi, noise_pct, n_a=0, n_b=0, mde_pct=2.0):
    """-> (verdict, text L, more_runs). verdict: gain | loss | no_effect | inconclusive."""
    if est is None or lo is None or hi is None:
        return "inconclusive", L("Inconclusive: not enough valid runs.", "Inconclusivo: execuções válidas insuficientes."), None
    noise = max(0.5, float(noise_pct or 0.0))
    n_min = min(n_a or 0, n_b or 0)
    if lo > 0 and est >= noise:
        return "gain", _bench_Lv("Measured gain: %s%% (95%% CI %s to %s%%), above this test's noise (%s%%).",
                                 "Ganho medido: %s%% (IC 95%% de %s a %s%%), acima do ruído deste teste (%s%%).",
                                 (est, 1), (lo, 1), (hi, 1), (noise, 1)), 0
    if hi < 0 and -est >= noise:
        return "loss", _bench_Lv("Measured loss: %s%% (95%% CI %s to %s%%), above this test's noise (%s%%).",
                                 "Perda medida: %s%% (IC 95%% de %s a %s%%), acima do ruído deste teste (%s%%).",
                                 (est, 1), (lo, 1), (hi, 1), (noise, 1)), 0
    if lo >= -noise and hi <= noise:
        return "no_effect", _bench_Lv("No measurable effect: the whole 95%% CI (%s to %s%%) is inside this test's noise "
                                      "(±%s%%). Below the noise of this test.",
                                      "Sem efeito medível: o IC 95%% inteiro (%s a %s%%) está dentro do ruído deste teste "
                                      "(±%s%%). Abaixo do ruído deste teste.", (lo, 1), (hi, 1), (noise, 1)), 0
    target = max(abs(est), noise, mde_pct)
    need = bench_runs_needed(noise, target) or 0
    more = max(0, need - n_min)
    if abs(est) < noise:
        txt = _bench_Lv("Inconclusive, below the noise of this test: difference %s%% with noise ±%s%% (95%% CI %s to %s%%). "
                        "About %s more runs per side would be needed.",
                        "Inconclusivo, abaixo do ruído deste teste: diferença de %s%% com ruído de ±%s%% (IC 95%% de %s a %s%%). "
                        "Precisaria de cerca de %s execuções a mais por lado.",
                        (est, 1), (noise, 1), (lo, 1), (hi, 1), more)
    else:
        txt = _bench_Lv("Inconclusive: %s%% but the 95%% CI (%s to %s%%) is too wide. About %s more runs per side would be needed.",
                        "Inconclusivo: %s%%, mas o IC 95%% (%s a %s%%) está largo demais. Precisaria de cerca de %s execuções "
                        "a mais por lado.", (est, 1), (lo, 1), (hi, 1), more)
    return "inconclusive", txt, more


# ---------------------------------------------------------------------------
# Run store (volt_data/runs/runs.json + series/<id>.json + raw files)
# ---------------------------------------------------------------------------

def _bench_load_runs():
    data = read_json(BENCH_RUNS_FILE, [])
    return data if isinstance(data, list) else []


def bench_run_save(run, series=None):
    with _BENCH_LOCK:
        run = dict(run)
        run.setdefault("id", _bench_id("r"))
        run.setdefault("when", now_iso())
        runs = [r for r in _bench_load_runs() if r.get("id") != run["id"]]
        runs.append(run)
        if len(runs) > BENCH_MAX_RUNS:
            for old in runs[:len(runs) - BENCH_MAX_RUNS]:
                try:
                    os.remove(os.path.join(BENCH_SERIES_DIR, _bench_safe_name(old.get("id")) + ".json"))
                except OSError:
                    pass
            runs = runs[-BENCH_MAX_RUNS:]
        write_json(BENCH_RUNS_FILE, runs)
        if series is not None:
            write_json(os.path.join(BENCH_SERIES_DIR, _bench_safe_name(run["id"]) + ".json"), series, indent=None)
    emit("bench_run", {"id": run["id"], "type": run.get("type")})
    return run


def bench_runs_list(limit=200, kind=None):
    if DEMO:
        _bench_demo_seed()
    runs = _bench_load_runs()
    if kind:
        runs = [r for r in runs if r.get("type") == kind]
    return list(reversed(runs))[:limit]


def bench_run_get(run_id):
    for r in _bench_load_runs():
        if r.get("id") == run_id:
            out = dict(r)
            out["series"] = read_json(os.path.join(BENCH_SERIES_DIR, _bench_safe_name(run_id) + ".json"), None)
            return out
    return None


def bench_run_delete(run_id):
    with _BENCH_LOCK:
        runs = _bench_load_runs()
        keep = [r for r in runs if r.get("id") != run_id]
        if len(keep) == len(runs):
            return False
        write_json(BENCH_RUNS_FILE, keep)
        try:
            os.remove(os.path.join(BENCH_SERIES_DIR, _bench_safe_name(run_id) + ".json"))
        except OSError:
            pass
    return True


def bench_ab_results(limit=100):
    data = read_json(BENCH_AB_FILE, [])
    data = data if isinstance(data, list) else []
    return list(reversed(data))[:limit]


def _bench_ab_save(res):
    with _BENCH_LOCK:
        data = read_json(BENCH_AB_FILE, [])
        data = data if isinstance(data, list) else []
        data.append(res)
        write_json(BENCH_AB_FILE, data[-300:])


def bench_last_noise(workload=None):
    """Most recent measured noise (CV %) of a Tune Lab session, optionally for one workload."""
    for r in bench_ab_results(300):
        if workload and r.get("workload") != workload:
            continue
        if r.get("noise_pct") is not None:
            return {"noise_pct": r["noise_pct"], "workload": r.get("workload"), "when": r.get("when")}
    return None


def bench_conditions():
    c = {"when": now_iso(), "python": sys.version.split()[0], "volt": APP_VERSION, "demo": DEMO, "dry": DRY_RUN,
         "numpy": HAVE_NUMPY}
    try:
        ps = power_source() or {}
        c["on_ac"] = ps.get("on_ac")
        c["battery_pct"] = ps.get("battery_pct")
    except Exception:
        c["on_ac"] = None
    try:
        c["power_mode"] = (power_overlay_get() or {}).get("key")
    except Exception:
        c["power_mode"] = None
    try:
        c["power_scheme"] = power_active_scheme()
    except Exception:
        c["power_scheme"] = None
    return c


def _bench_state_snapshot():
    try:
        return sorted(it.get("id") for it in (cat_items() or []) if (it.get("state_simple") or it.get("state")) == "on")
    except Exception:
        return None


def _bench_sensor_summary(series):
    out = {}
    if not series:
        return out
    keys = ("cpu_util", "cpu_eff_mhz", "gpu_util", "gpu_clock", "gpu_mem_clock", "gpu_temp", "gpu_power_w",
            "gpu_power_limit_w", "ram_used_gb")
    for k in keys:
        vals = [safe_float(s.get(k)) for s in series if isinstance(s, dict)]
        vals = [v for v in vals if v is not None]
        if vals:
            out[k] = {"avg": _bench_r(sum(vals) / len(vals), 1), "min": _bench_r(min(vals), 1), "max": _bench_r(max(vals), 1)}
    reasons = collections.Counter()
    for s in series:
        if isinstance(s, dict):
            for r in s.get("gpu_reasons") or []:
                reasons[str(r)] += 1
    if reasons:
        out["gpu_reasons"] = dict(reasons.most_common(8))
    out["samples"] = len(series)
    return out


def _bench_sensors_start():
    try:
        sensors_start(interval_ms=1000)
        return True
    except Exception:
        log("bench: sensors stream not available", level="warn")
        return False


def _bench_sensors_stop(started):
    if not started:
        return []
    try:
        return sensors_stop() or []
    except Exception:
        return []


# ---------------------------------------------------------------------------
# PresentMon capture
# ---------------------------------------------------------------------------

def bench_presentmon_cmd(exe, out_csv, seconds, pid=None, process_name=None, delay=0, version=None, hybrid=False):
    """Argument list for the PresentMon console. 2.x syntax by default (verified flags of v2.6.0); 1.x gets the
    single-dash variant. Always a private ETW session (--session_name VOLT) so a user's own session is untouched."""
    v1 = bool(version) and str(version).split(".")[0] == "1"
    d = "-" if v1 else "--"
    args = [exe]
    if pid:
        args += [d + "process_id", str(int(pid))]
    elif process_name:
        args += [d + "process_name", str(process_name)]
    args += [d + "output_file", out_csv, d + "timed", str(int(seconds)), d + "terminate_after_timed",
             d + "stop_existing_session", d + "session_name", "VOLT"]
    args += [d + "no_top"] if v1 else ["--no_console_stats"]
    if delay:
        args += [d + "delay", str(int(delay))]
    if hybrid and not v1 and version and _tools_version_key(version) >= (2, 6):
        args += ["--track_hybrid_present"]
    return args


def bench_processes():
    """Process picker for capture: games first, then the busiest processes."""
    try:
        procs = process_list() or []
    except Exception:
        procs = []
    game_exes = set()
    try:
        for g in games_list() or []:
            if g.get("exe"):
                game_exes.add(os.path.basename(str(g["exe"])).lower())
    except Exception:
        pass
    skip = {"system", "idle", "system idle process", "registry", "smss.exe", "csrss.exe", "wininit.exe",
            "services.exe", "lsass.exe", "svchost.exe", "fontdrvhost.exe", "winlogon.exe", "dwm.exe", "conhost.exe",
            "memory compression", "python.exe", "pythonw.exe", "msedge.exe", "msedgewebview2.exe", "runtimebroker.exe",
            "searchhost.exe", "startmenuexperiencehost.exe", "sihost.exe", "ctfmon.exe", "taskhostw.exe"}
    out = []
    for p in procs:
        name = str(p.get("name") or "")
        low = name.lower()
        is_game = low in game_exes or low in ("cs2.exe", "deadlock.exe", "project8.exe", "rocketleague.exe",
                                              "acs.exe", "civilizationvi.exe", "lethal company.exe", "splitfiction.exe")
        if not is_game and (low in skip or (safe_float(p.get("mem_mb"), 0) or 0) < 80):
            continue
        out.append({"pid": p.get("pid"), "name": name, "cpu_pct": p.get("cpu_pct"), "mem_mb": p.get("mem_mb"),
                    "game": is_game})
    out.sort(key=lambda r: (not r["game"], -(safe_float(r.get("cpu_pct"), 0) or 0)))
    return out[:60]


def _bench_resolve_target(pid=None, process=None):
    """-> (pid, name). Raises ApiError when the process is not running."""
    if DEMO or not IS_WIN:
        return (safe_int(pid) or 4242), (process or "cs2.exe")
    procs = []
    try:
        procs = process_list() or []
    except Exception:
        pass
    if pid:
        pid = safe_int(pid)
        for p in procs:
            if safe_int(p.get("pid")) == pid:
                return pid, p.get("name")
        if HAVE_PSUTIL:
            try:
                if psutil.pid_exists(pid):
                    return pid, psutil.Process(pid).name()
            except Exception:
                pass
        raise ApiError(404, _bench_Lv("Process %s is not running.", "O processo %s não está rodando.", pid))
    if process:
        want = str(process).lower()
        if not want.endswith(".exe"):
            want += ".exe"
        hits = [p for p in procs if str(p.get("name") or "").lower() == want]
        if hits:
            hits.sort(key=lambda p: -(safe_float(p.get("mem_mb"), 0) or 0))
            return safe_int(hits[0].get("pid")), hits[0].get("name")
        raise ApiError(404, _bench_Lv("%s is not running. Open the game first, then start the capture.",
                                      "%s não está rodando. Abra o jogo primeiro e depois inicie a captura.", process))
    raise ApiError(400, L("Choose a game process to capture.", "Escolha o processo do jogo para capturar."))


def _bench_demo_trace(seconds=60, fps=212.0, seed=7, effect_pct=0.0):
    """Realistic CS2-like trace on his laptop (RTX 4060 Laptop, 200 Hz screen on the iGPU)."""
    rng = random.Random(seed)
    base = 1000.0 / (fps * (1.0 + effect_pct / 100.0))
    out = []
    t = 0.0
    phase = 0.0
    while t < seconds * 1000.0:
        phase += 0.0015
        v = base * (1.0 + 0.05 * math.sin(phase)) * (1.0 + rng.gauss(0, 0.06))
        r = rng.random()
        if r < 0.0025:
            v *= rng.uniform(2.2, 3.5)
        elif r < 0.00012 + 0.0025:
            v = rng.uniform(52.0, 75.0)
        v = max(1.0, v)
        out.append(round(v, 4))
        t += v
    return out


def _bench_write_demo_csv(path, ft, app="cs2.exe", pid=4242):
    hdr = ["Application", "ProcessID", "SwapChainAddress", "PresentRuntime", "SyncInterval", "PresentFlags", "AllowsTearing",
           "PresentMode", "HybridPresent", "TimeInMs", "MsBetweenSimulationStart", "MsBetweenPresents",
           "MsBetweenDisplayChange", "MsInPresentAPI", "MsRenderPresentLatency", "MsUntilDisplayed", "CPUStartTimeInMs",
           "MsBetweenAppStart", "MsCPUBusy", "MsCPUWait", "MsGPULatency", "MsGPUTime", "MsGPUBusy", "MsGPUWait",
           "MsAnimationError", "AnimationTime", "MsFlipDelay", "MsAllInputToPhotonLatency", "MsClickToPhotonLatency"]
    rng = random.Random(len(ft))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(hdr)
    t = 0.0
    for i, v in enumerate(ft):
        t += v
        gpu = v * rng.uniform(0.82, 0.97)
        w.writerow([app, pid, "0x1F2A3B4C5D0", "DXGI", 0, 512, 1, "Hardware Composed: Independent Flip", 1,
                    "%.4f" % t, "NA", "%.4f" % v, "%.4f" % v, "0.2100", "%.4f" % (v * 1.4), "%.4f" % (v * 1.6),
                    "%.4f" % (t - v), "%.4f" % v, "%.4f" % (v * 0.7), "%.4f" % (v * 0.3), "0.4000", "%.4f" % gpu,
                    "%.4f" % gpu, "%.4f" % (v - gpu), "NA", "NA", "NA", "NA", "NA"])
        if i % 5 == 0:
            w.writerow(["dwm.exe", 1268, "0x224B280A1C0", "Other", 1, 0, 0, "Composed: Flip", 0, "%.4f" % t, "NA",
                        "5.0000", "5.0000", "0.1", "NA", "NA", "%.4f" % t, "NA", "NA", "NA", "NA", "NA", "NA", "NA",
                        "NA", "NA", "NA", "NA", "NA"])
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(buf.getvalue())


def _bench_build_run(rtype, parsed, trace, label=None, game=None, sensors=None, raw_file=None, trim_s=0.0, extra=None):
    m = bench_frame_metrics(trace["frametimes"], trim_s=trim_s, gpubusy=trace.get("gpubusy"), display=trace.get("display"))
    run = {"id": _bench_id("r"), "type": rtype, "label": label or game or trace.get("app") or rtype, "when": now_iso(),
           "game": game or trace.get("app") or parsed.get("game"), "metrics": m,
           "latency": _bench_latency_summary(trace.get("latency")),
           "present": {"mode": trace.get("presentmode"), "sync_interval": trace.get("syncinterval"),
                       "allows_tearing": trace.get("allowstearing"), "hybrid_pct": trace.get("hybrid_pct"),
                       "runtime": trace.get("runtime"), "dropped": trace.get("dropped"),
                       "not_displayed": trace.get("not_displayed")},
           "source": {"schema": parsed.get("schema"), "present_col": trace.get("present_col"),
                      "display_col": trace.get("display_col"), "swapchains": parsed.get("swapchains"),
                      "other_groups": parsed.get("other_groups"), "unit_ok": trace.get("unit_ok")},
           "notes": list(parsed.get("notes") or []), "sensors": sensors or {}, "state_snapshot": _bench_state_snapshot(),
           "conditions": bench_conditions(), "raw_file": raw_file, "verified": True, "labels": BENCH_LABELS}
    if m.get("ok") and not m.get("p01_available"):
        run["notes"].append(L("0.1% low not shown: the run needs at least 10,000 frames (10 in the slowest 0.1%).",
                              "0.1% low não mostrado: a execução precisa de pelo menos 10.000 quadros (10 no 0,1% mais lento)."))
    if m.get("ok") and not m.get("p1_reliable"):
        run["notes"].append(L("Short run: 1% low is indicative (under 1,000 frames).",
                              "Execução curta: o 1% low é só indicativo (menos de 1.000 quadros)."))
    if extra:
        run.update(extra)
    return run, _bench_series(trace["frametimes"])


def _bench_capture_once(job, pid, name, seconds, delay=3, pct0=0, pct1=100, demo_effect=0.0, demo_seed=7):
    """One PresentMon capture -> (parsed, trace, raw_path, sensors_series). Raises ApiError on failure."""
    os.makedirs(BENCH_RAW_DIR, exist_ok=True)
    out = os.path.join(BENCH_RAW_DIR, "cap_%s_%s.csv" % (ts_compact(), _bench_safe_name(os.path.splitext(name or "game")[0])))
    if DEMO or not IS_WIN:
        steps = 5
        for i in range(steps):
            if job_cancelled(job):
                raise ApiError(409, L("Cancelled.", "Cancelado."))
            job_progress(job, pct0 + (pct1 - pct0) * i / steps, _bench_Lv("Capturing %s (simulated) ...",
                                                                           "Capturando %s (simulado) ...", name))
            time.sleep(0.02)
        ft = _bench_demo_trace(seconds=min(seconds, 120), seed=demo_seed, effect_pct=demo_effect)
        _bench_write_demo_csv(out, ft, app=name or "cs2.exe", pid=pid or 4242)
        series = [{"t": time.time(), "cpu_util": 38 + i % 5, "cpu_eff_mhz": 3350 - i * 3, "gpu_util": 97, "gpu_clock": 2505,
                   "gpu_temp": 72 + i % 3, "gpu_power_w": 78.5, "gpu_power_limit_w": 80.0, "gpu_reasons": ["sw_power_cap"]}
                  for i in range(10)]
    else:
        exe = tools_find("presentmon")
        if not exe:
            raise ApiError(400, L("PresentMon was not found. Download PresentMon-2.6.0-x64.exe and put it in VOLT's tools folder.",
                                  "PresentMon não foi encontrado. Baixe o PresentMon-2.6.0-x64.exe e coloque na pasta tools do VOLT."),
                           detail=(tools_get("presentmon") or {}).get("url", ""))
        hybrid = False
        try:
            hybrid = bool((hw_detect() or {}).get("hybrid"))
        except Exception:
            pass
        cmd = bench_presentmon_cmd(exe, out, seconds, pid=pid, delay=delay, version=tools_version("presentmon"), hybrid=hybrid)
        errlog = out[:-4] + ".log"
        started = _bench_sensors_start()
        proc = None
        try:
            with open(errlog, "w", encoding="utf-8") as ef:
                proc = subprocess.Popen(cmd, stdout=ef, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        creationflags=CREATE_NO_WINDOW, cwd=os.path.dirname(exe))
                t0 = time.time()
                limit = delay + seconds + 15
                while proc.poll() is None:
                    el = time.time() - t0
                    if job_cancelled(job):
                        proc.terminate()
                        raise ApiError(409, L("Cancelled.", "Cancelado."))
                    if el > limit:
                        proc.kill()
                        break
                    left = max(0, int(delay + seconds - el))
                    job_progress(job, pct0 + (pct1 - pct0) * min(1.0, el / float(delay + seconds)) * 0.95,
                                 _bench_Lv("Capturing %s: %s s left", "Capturando %s: faltam %s s", name, left))
                    time.sleep(0.5)
        except ApiError:
            raise
        except Exception as e:
            log_exc("bench: PresentMon")
            raise ApiError(500, L("PresentMon failed to start.", "O PresentMon não conseguiu iniciar."), detail=str(e))
        finally:
            series = _bench_sensors_stop(started)
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
    if not os.path.exists(out) or os.path.getsize(out) < 64:
        detail = ""
        try:
            with open(out[:-4] + ".log", "r", encoding="utf-8", errors="replace") as f:
                detail = f.read()[-800:]
        except OSError:
            pass
        raise ApiError(500, L("PresentMon recorded no frames. Common causes: the game was minimized or closed, an anti-cheat "
                              "blocked the capture, or NVIDIA FrameView is open (it holds the same Windows trace). "
                              "Keep the game in focus and try again.",
                              "O PresentMon não gravou quadros. Causas comuns: o jogo estava minimizado ou fechado, um anti-cheat "
                              "bloqueou a captura, ou o NVIDIA FrameView está aberto (ele segura o mesmo rastreamento do Windows). "
                              "Deixe o jogo em foco e tente de novo."), detail=detail)
    parsed = bench_parse_file(out, pid=pid)
    if not parsed.get("ok"):
        raise ApiError(500, parsed.get("error") or L("Capture could not be read.", "A captura não pôde ser lida."))
    return parsed, parsed["traces"][0], out, series


def bench_capture(job, pid=None, process=None, seconds=60, label=None, delay=3, trim_s=0.0):
    seconds = int(clamp(safe_int(seconds, 60) or 60, 5, 1800))
    delay = int(clamp(safe_int(delay, 3) or 0, 0, 60))
    pid, name = _bench_resolve_target(pid, process)
    job_progress(job, 1, _bench_Lv("Starting capture of %s (%s s, starts in %s s)",
                                   "Iniciando captura de %s (%s s, começa em %s s)", name, seconds, delay))
    parsed, trace, raw, series = _bench_capture_once(job, pid, name, seconds, delay=delay, pct0=2, pct1=92)
    job_progress(job, 95, L("Computing statistics", "Calculando estatísticas"))
    run, ser = _bench_build_run("capture", parsed, trace, label=label, game=name, sensors=_bench_sensor_summary(series),
                                raw_file=raw, trim_s=trim_s, extra={"simulated": bool(DEMO or not IS_WIN)})
    if not run["metrics"].get("ok"):
        raise ApiError(500, run["metrics"].get("error"))
    bench_run_save(run, ser)
    return run


# ---------------------------------------------------------------------------
# Import (CSV/JSON from PresentMon, CapFrameX, FrameView). Only from allowed folders.
# ---------------------------------------------------------------------------

def bench_import_roots():
    roots = []
    try:
        roots += tools_capframex_dirs()
    except Exception:
        pass
    roots += [TOOLS_DIR, PATHS["runs"]]
    out, seen = [], set()
    for r in roots:
        try:
            rr = os.path.realpath(os.path.abspath(r))
        except Exception:
            continue
        k = os.path.normcase(rr)
        if k not in seen:
            seen.add(k)
            out.append(rr)
    return out


def _bench_check_import_path(path):
    p = str(path or "").strip().strip('"')
    if not p or "\x00" in p or not os.path.isabs(p) or p.startswith("\\\\") or p.startswith("//"):
        raise ApiError(400, L("Give the full path of a file inside an allowed folder.",
                              "Informe o caminho completo de um arquivo dentro de uma pasta permitida."))
    real = os.path.realpath(p)
    ok = False
    for root in bench_import_roots():
        try:
            if os.path.normcase(os.path.commonpath([real, root])) == os.path.normcase(root):
                ok = True
                break
        except ValueError:
            continue
    if not ok:
        raise ApiError(403, L("Refused: VOLT only imports from Documents\\CapFrameX, VOLT's tools folder and volt_data\\runs. "
                              "Copy the file to volt_data\\runs\\importar and try again.",
                              "Recusado: o VOLT só importa de Documentos\\CapFrameX, da pasta tools do VOLT e de volt_data\\runs. "
                              "Copie o arquivo para volt_data\\runs\\importar e tente de novo."),
                       detail=anonymize_path(p))
    if not os.path.isfile(real):
        raise ApiError(404, L("File not found.", "Arquivo não encontrado."), detail=anonymize_path(p))
    if os.path.splitext(real)[1].lower() not in (".csv", ".json", ".txt", ".hml"):
        raise ApiError(400, L("Only .csv or .json frametime files.", "Só arquivos de frametime .csv ou .json."))
    return real


def bench_importable(limit=60):
    try:
        os.makedirs(BENCH_INBOX_DIR, exist_ok=True)
    except OSError:
        pass
    out = []
    for root in bench_import_roots():
        if os.path.normcase(root) == os.path.normcase(os.path.realpath(PATHS["runs"])):
            scan = [(BENCH_INBOX_DIR, 1)]
        else:
            scan = [(root, 3)]
        for folder, depth in scan:
            base = folder.rstrip("\\/").count(os.sep)
            try:
                for dp, dn, fns in os.walk(folder):
                    if dp.rstrip("\\/").count(os.sep) - base >= depth:
                        dn[:] = []
                    for fn in fns:
                        if os.path.splitext(fn)[1].lower() in (".csv", ".json"):
                            fp = os.path.join(dp, fn)
                            try:
                                st = os.stat(fp)
                            except OSError:
                                continue
                            out.append({"path": fp, "name": fn, "size": st.st_size, "mtime": st.st_mtime,
                                        "when": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                                        "root": folder})
            except OSError:
                continue
    out.sort(key=lambda r: -r["mtime"])
    return out[:limit]


def bench_import(path, label=None, trim_s=0.0):
    real = _bench_check_import_path(path)
    parsed = bench_parse_file(real)
    if not parsed.get("ok"):
        raise ApiError(400, parsed.get("error") or L("Could not read the file.", "Não consegui ler o arquivo."))
    raw = real
    try:
        if os.path.normcase(os.path.commonpath([real, os.path.realpath(PATHS["runs"])])) != \
                os.path.normcase(os.path.realpath(PATHS["runs"])) and os.path.getsize(real) < 50 * 1024 * 1024:
            os.makedirs(BENCH_RAW_DIR, exist_ok=True)
            raw = os.path.join(BENCH_RAW_DIR, "imp_%s_%s" % (ts_compact(), _bench_safe_name(os.path.basename(real))))
            shutil.copy2(real, raw)
    except (OSError, ValueError):
        raw = real
    runs = []
    n = len(parsed["traces"])
    for i, tr in enumerate(parsed["traces"]):
        lab = label or os.path.splitext(os.path.basename(real))[0]
        if n > 1:
            lab = "%s #%d" % (lab, i + 1)
        run, ser = _bench_build_run("import", parsed, tr, label=lab, game=parsed.get("game") or tr.get("app"),
                                    raw_file=raw, trim_s=trim_s,
                                    extra={"imported_from": anonymize_path(real), "import_info": parsed.get("info")})
        if run["metrics"].get("ok"):
            bench_run_save(run, ser)
            runs.append(run)
    if not runs:
        raise ApiError(400, L("No run in the file had enough frames (50+).", "Nenhuma execução do arquivo tinha quadros suficientes (50+)."))
    return {"runs": runs, "schema": parsed.get("schema"), "notes": parsed.get("notes")}


def bench_manual(label, avg_fps, p1_low=None, game=None):
    a = safe_float(avg_fps)
    if a is None or a <= 0 or a > 2000:
        raise ApiError(400, L("Type a valid average FPS.", "Digite um FPS médio válido."))
    p1 = safe_float(p1_low)
    run = {"id": _bench_id("m"), "type": "manual", "label": label or "manual", "when": now_iso(), "game": game,
           "metrics": {"ok": True, "avg_fps": round(a, 2), "p1_low": round(p1, 2) if p1 else None, "n_frames": None,
                       "seconds": None, "frametime_ms": {}, "main_low": "unknown"},
           "verified": False, "conditions": bench_conditions(), "state_snapshot": _bench_state_snapshot(),
           "notes": [L("Typed by hand, not verified by VOLT.", "Digitado à mão, não verificado pelo VOLT.")]}
    return bench_run_save(run)


# ---------------------------------------------------------------------------
# Compare two runs
# ---------------------------------------------------------------------------

def bench_compare(a_id, b_id):
    ra, rb = bench_run_get(a_id), bench_run_get(b_id)
    if not ra or not rb:
        raise ApiError(404, L("Run not found.", "Execução não encontrada."))
    rows = []
    if ra.get("type") == "synthetic" or rb.get("type") == "synthetic":
        sa, sb = ra.get("synthetic") or {}, rb.get("synthetic") or {}
        specs = [("cpu", "sha256_1t_mbs", True), ("cpu", "sha256_nt_mbs", True), ("cpu", "zlib_nt_mbs", True),
                 ("cpu", "numpy_gflops", True), ("memory", "copy_1t_gbs", True), ("memory", "copy_nt_gbs", True),
                 ("disk", "seq_read_mbs", True), ("disk", "rnd4k_q1_p50_us", False), ("timer", "sleep1_python_p99_ms", False)]
        for part, key, higher in specs:
            va = (sa.get(part) or {}).get(key)
            vb = (sb.get(part) or {}).get(key)
            rows.append(_bench_cmp_row(part + "." + key, va, vb, higher))
    else:
        ma, mb = ra.get("metrics") or {}, rb.get("metrics") or {}
        for key, higher in (("avg_fps", True), ("p1_low", True), ("p1_low_pct", True), ("p01_low", True),
                            ("displayed_fps", True), ("stutter_pct", False), ("hitches_50ms", False)):
            rows.append(_bench_cmp_row(key, ma.get(key), mb.get(key), higher))
        rows.append(_bench_cmp_row("frametime_ms.p99", (ma.get("frametime_ms") or {}).get("p99"),
                                   (mb.get("frametime_ms") or {}).get("p99"), False))
    warnings = []
    ca, cb = ra.get("conditions") or {}, rb.get("conditions") or {}
    for key, msg in (("on_ac", L("Power source differs (AC vs battery): this comparison is not valid.",
                                 "Fonte de energia diferente (tomada x bateria): esta comparação não vale.")),
                     ("power_mode", L("Windows power mode differs between the runs.", "O modo de energia do Windows mudou entre as execuções.")),
                     ("python", L("Different Python versions: synthetic CPU numbers are not comparable.",
                                  "Versões de Python diferentes: os números sintéticos de CPU não são comparáveis."))):
        if ca.get(key) is not None and cb.get(key) is not None and ca.get(key) != cb.get(key):
            if key != "python" or ra.get("type") == "synthetic":
                warnings.append(msg)
    if (ra.get("game") or "").lower() != (rb.get("game") or "").lower() and ra.get("type") != "synthetic":
        warnings.append(L("Different games or processes.", "Jogos ou processos diferentes."))
    pa, pb = (ra.get("present") or {}).get("mode"), (rb.get("present") or {}).get("mode")
    if pa and pb and pa != pb:
        warnings.append(_bench_Lv("PresentMode changed (%s vs %s): the display path is different.",
                                  "O PresentMode mudou (%s x %s): o caminho da imagem é diferente.", pa, pb))
    if not ra.get("verified", True) or not rb.get("verified", True):
        warnings.append(L("One of the runs was typed by hand (not verified).", "Uma das execuções foi digitada à mão (não verificada)."))
    noise = bench_last_noise("game")
    main = next((r for r in rows if r["key"] in ("avg_fps", "cpu.sha256_nt_mbs")), None)
    if noise and main and main.get("delta_pct") is not None:
        if abs(main["delta_pct"]) < noise["noise_pct"]:
            verdict = _bench_Lv("Difference of %s%% is below the noise measured in your last in-game Tune Lab (±%s%%).",
                                "A diferença de %s%% está abaixo do ruído medido no seu último Tune Lab no jogo (±%s%%).",
                                (main["delta_pct"], 1), (noise["noise_pct"], 1))
        else:
            verdict = _bench_Lv("Difference of %s%% is above the noise of your last in-game Tune Lab (±%s%%), but these are "
                                "single runs: confirm with the Tune Lab.",
                                "A diferença de %s%% está acima do ruído do seu último Tune Lab no jogo (±%s%%), mas são "
                                "execuções únicas: confirme com o Tune Lab.", (main["delta_pct"], 1), (noise["noise_pct"], 1))
    else:
        verdict = L("Single runs have no noise band: treat differences under about 3% as noise. For an honest verdict use the "
                    "Tune Lab (repeated, interleaved runs).",
                    "Execuções únicas não têm faixa de ruído: trate diferenças abaixo de uns 3% como ruído. Para um veredito "
                    "honesto use o Tune Lab (execuções repetidas e intercaladas).")
    strip = lambda r: {k: v for k, v in r.items() if k != "series"}
    return {"a": strip(ra), "b": strip(rb), "rows": rows, "warnings": warnings, "verdict": verdict,
            "series": {"a": ra.get("series"), "b": rb.get("series")}}


def _bench_cmp_row(key, va, vb, higher_better):
    d = None
    if va not in (None, 0) and vb is not None:
        try:
            d = round(100.0 * (float(vb) / float(va) - 1.0), 2)
        except (TypeError, ValueError, ZeroDivisionError):
            d = None
    better = None
    if d is not None:
        better = (d > 0) if higher_better else (d < 0)
    return {"key": key, "a": va, "b": vb, "delta_pct": d, "higher_better": higher_better, "b_better": better}


# ---------------------------------------------------------------------------
# Synthetic quick test (no TOTAL score; every number has its unit and an honest label)
# ---------------------------------------------------------------------------

def _bench_parallel(fn_work, threads, seconds):
    """Run fn_work() (returns units of work done per call) on N threads started together; common window."""
    barrier = threading.Barrier(threads + 1)
    stop = threading.Event()
    counts = [0] * threads

    def worker(i):
        try:
            barrier.wait(10)
        except threading.BrokenBarrierError:
            return
        c = 0
        while not stop.is_set():
            c += fn_work()
        counts[i] = c

    ths = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(threads)]
    for t in ths:
        t.start()
    barrier.wait(10)
    t0 = time.perf_counter()
    time.sleep(seconds)
    stop.set()
    for t in ths:
        t.join(30)
    dt = time.perf_counter() - t0
    return sum(counts) / dt


def _bench_cpu_test(seconds=3.0):
    import zlib
    threads = os.cpu_count() or 4
    blob = os.urandom(1 << 20)
    text = (b"VOLT benchmark text block, frametime 4.166 ms, 1% low, CS2 de_mirage 1920x1080 " * 13000)[:1 << 20]
    sha = lambda: (hashlib.sha256(blob).digest(), len(blob))[1]
    zl = lambda: (zlib.compress(text, 1), len(text))[1]
    res = {"threads": threads, "python": sys.version.split()[0], "zlib": getattr(zlib, "ZLIB_RUNTIME_VERSION", None)}
    res["sha256_1t_mbs"] = round(_bench_parallel(sha, 1, seconds) / 1e6, 1)
    res["sha256_nt_mbs"] = round(_bench_parallel(sha, threads, seconds) / 1e6, 1)
    res["zlib_1t_mbs"] = round(_bench_parallel(zl, 1, seconds) / 1e6, 1)
    res["zlib_nt_mbs"] = round(_bench_parallel(zl, threads, seconds) / 1e6, 1)
    res["scaling"] = round(res["sha256_nt_mbs"] / res["sha256_1t_mbs"], 2) if res["sha256_1t_mbs"] else None
    res["numpy_gflops"] = None
    if HAVE_NUMPY:
        try:
            n = 1024
            a = np.random.rand(n, n)
            b = np.random.rand(n, n)
            a.dot(b)
            best = None
            for _ in range(3):
                t0 = time.perf_counter()
                a.dot(b)
                dt = time.perf_counter() - t0
                best = dt if best is None else min(best, dt)
            res["numpy_gflops"] = round(2.0 * n ** 3 / best / 1e9, 1)
        except Exception:
            res["numpy_gflops"] = None
    return res


def _bench_memory_test(size_mb=256, reps=5):
    size = int(size_mb) * 1024 * 1024
    src = (ctypes.c_char * size)()
    dst = (ctypes.c_char * size)()
    ctypes.memset(src, 1, size)          # first touch outside the timer
    ctypes.memset(dst, 0, size)
    best = None
    for _ in range(reps):
        t0 = time.perf_counter()
        ctypes.memmove(dst, src, size)
        dt = time.perf_counter() - t0
        best = dt if best is None else min(best, dt)
    one = size / best / 1e9
    threads = max(1, min(8, (os.cpu_count() or 4) // 2))
    chunk = size // threads
    best_n = None
    base_s = ctypes.addressof(src)
    base_d = ctypes.addressof(dst)
    for _ in range(reps):
        barrier = threading.Barrier(threads + 1)

        def mv(i):
            barrier.wait()
            ctypes.memmove(base_d + i * chunk, base_s + i * chunk, chunk)

        ths = [threading.Thread(target=mv, args=(i,)) for i in range(threads)]
        for t in ths:
            t.start()
        barrier.wait()
        t0 = time.perf_counter()
        for t in ths:
            t.join()
        dt = time.perf_counter() - t0
        best_n = dt if best_n is None else min(best_n, dt)
    del src, dst
    return {"copy_1t_gbs": round(one, 2), "copy_nt_gbs": round(chunk * threads / best_n / 1e9, 2), "threads": threads,
            "buffer_mb": int(size_mb)}


def _bench_diskspd(exe, folder, file_mb=512, seconds=5):
    import xml.etree.ElementTree as ET
    target = os.path.join(folder, "volt_diskspd.dat")
    recipes = [("seq_read", ["-b1M", "-o8", "-t1", "-w0"]), ("seq_write", ["-b1M", "-o8", "-t1", "-w100", "-Zr"]),
               ("rnd4k_q1", ["-b4K", "-o1", "-t1", "-r", "-w0"])]
    out = {}
    try:
        for name, extra in recipes:
            cmd = [exe, "-c%dM" % int(file_mb)] + extra + ["-W2", "-d%d" % int(seconds), "-Su", "-L", "-Rxml", target]
            r = subprocess.run(cmd, capture_output=True, timeout=seconds + 60, creationflags=CREATE_NO_WINDOW)
            xml = r.stdout.decode("utf-8", errors="replace")
            root = ET.fromstring(xml[xml.find("<"):]) if "<" in xml else None
            if root is None:
                continue
            secs = safe_float(root.findtext(".//TimeSpan/TestTimeSeconds"), None) or float(seconds)
            rb = sum(safe_float(e.text, 0) or 0 for e in root.iter("ReadBytes"))
            wb = sum(safe_float(e.text, 0) or 0 for e in root.iter("WriteBytes"))
            rc = sum(safe_float(e.text, 0) or 0 for e in root.iter("ReadCount"))
            lat = {}
            for b in root.iter("Bucket"):
                p = safe_float(b.findtext("Percentile"))
                v = safe_float(b.findtext("ReadMilliseconds"))
                if p is not None and v is not None:
                    lat[round(p, 1)] = v
            if name == "seq_read":
                out["seq_read_mbs"] = round(rb / secs / 1e6, 1)
            elif name == "seq_write":
                out["seq_write_mbs"] = round(wb / secs / 1e6, 1)
            else:
                out["rnd4k_q1_iops"] = round(rc / secs)
                if 50.0 in lat:
                    out["rnd4k_q1_p50_us"] = round(lat[50.0] * 1000.0, 1)
                if 99.0 in lat:
                    out["rnd4k_q1_p99_us"] = round(lat[99.0] * 1000.0, 1)
    finally:
        try:
            os.remove(target)
        except OSError:
            pass
    return out


def _bench_disk_unbuffered(folder, file_mb=512, rand_s=3.0):
    """Windows: CreateFileW with FILE_FLAG_NO_BUFFERING (+ WRITE_THROUGH for the write), page-aligned VirtualAlloc
    buffers, sequential 1 MiB write/read and 4 KiB random reads at queue depth 1 (latency p50/p99)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                ctypes.c_uint32, ctypes.c_void_p]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]
    k32.VirtualAlloc.restype = ctypes.c_void_p
    k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
    k32.VirtualFree.restype = ctypes.c_int
    k32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    k32.WriteFile.restype = ctypes.c_int
    k32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    k32.ReadFile.restype = ctypes.c_int
    k32.SetFilePointerEx.argtypes = [ctypes.c_void_p, ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint32]
    k32.SetFilePointerEx.restype = ctypes.c_int
    k32.FlushFileBuffers.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    CREATE_ALWAYS, OPEN_EXISTING = 2, 3
    NO_BUFFERING, WRITE_THROUGH = 0x20000000, 0x80000000
    INVALID = ctypes.c_void_p(-1).value
    block = 1 << 20
    nblocks = int(file_mb)
    path = os.path.join(folder, "volt_disk_test.dat")
    buf = k32.VirtualAlloc(None, block, 0x3000, 0x04)
    small = k32.VirtualAlloc(None, 4096, 0x3000, 0x04)
    if not buf or not small:
        raise OSError("VirtualAlloc failed")
    done = ctypes.c_uint32(0)
    res = {}
    try:
        ctypes.memmove(buf, os.urandom(block), block)
        h = k32.CreateFileW(path, GENERIC_WRITE, 0, None, CREATE_ALWAYS, NO_BUFFERING | WRITE_THROUGH, None)
        if not h or h == INVALID:
            raise OSError("CreateFileW(write) failed: %d" % ctypes.get_last_error())
        try:
            t0 = time.perf_counter()
            for _ in range(nblocks):
                if not k32.WriteFile(h, buf, block, ctypes.byref(done), None) or done.value != block:
                    raise OSError("WriteFile failed: %d" % ctypes.get_last_error())
            k32.FlushFileBuffers(h)
            res["seq_write_mbs"] = round(nblocks * block / (time.perf_counter() - t0) / 1e6, 1)
        finally:
            k32.CloseHandle(h)
        h = k32.CreateFileW(path, GENERIC_READ, 1, None, OPEN_EXISTING, NO_BUFFERING, None)
        if not h or h == INVALID:
            raise OSError("CreateFileW(read) failed: %d" % ctypes.get_last_error())
        try:
            t0 = time.perf_counter()
            for _ in range(nblocks):
                if not k32.ReadFile(h, buf, block, ctypes.byref(done), None) or done.value != block:
                    raise OSError("ReadFile failed: %d" % ctypes.get_last_error())
            res["seq_read_mbs"] = round(nblocks * block / (time.perf_counter() - t0) / 1e6, 1)
            rng = random.Random(3)
            pages = nblocks * (block // 4096)
            lats = []
            end = time.perf_counter() + rand_s
            while time.perf_counter() < end and len(lats) < 200000:
                off = rng.randrange(pages) * 4096
                t1 = time.perf_counter()
                k32.SetFilePointerEx(h, off, None, 0)
                ok = k32.ReadFile(h, small, 4096, ctypes.byref(done), None)
                lats.append(time.perf_counter() - t1)
                if not ok:
                    break
            if lats:
                s = sorted(lats)
                res["rnd4k_q1_iops"] = round(len(s) / sum(s))
                res["rnd4k_q1_p50_us"] = round(_bench_pct(s, 0.5) * 1e6, 1)
                res["rnd4k_q1_p99_us"] = round(_bench_pct(s, 0.99) * 1e6, 1)
        finally:
            k32.CloseHandle(h)
    finally:
        k32.VirtualFree(buf, 0, 0x8000)
        k32.VirtualFree(small, 0, 0x8000)
        try:
            os.remove(path)
        except OSError:
            pass
    return res


def _bench_disk_cached(folder, file_mb=128):
    path = os.path.join(folder, "volt_disk_cached.dat")
    block = os.urandom(1 << 20)
    try:
        t0 = time.perf_counter()
        with open(path, "wb") as f:
            for _ in range(file_mb):
                f.write(block)
            f.flush()
            os.fsync(f.fileno())
        w = file_mb * len(block) / (time.perf_counter() - t0) / 1e6
        t0 = time.perf_counter()
        with open(path, "rb") as f:
            while f.read(1 << 20):
                pass
        r = file_mb * len(block) / (time.perf_counter() - t0) / 1e6
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return {"seq_write_mbs": round(w, 1), "seq_read_mbs": round(r, 1)}


def _bench_disk_test(file_mb=512):
    folder = tempfile.gettempdir()        # local AppData temp: never a OneDrive-synced folder
    drive = os.path.splitdrive(folder)[0] or folder[:3]
    exe = tools_find("diskspd")
    note_common = L("Temporary file in %TEMP%, deleted afterwards. A nearly full, DRAM-less SSD writes slower once its cache fills.",
                    "Arquivo temporário em %TEMP%, apagado no fim. Um SSD quase cheio e sem DRAM grava mais devagar quando o cache enche.")
    if exe and IS_WIN:
        try:
            r = _bench_diskspd(exe, folder, file_mb=file_mb)
            if r:
                r.update(method="diskspd", drive=drive, file_mb=file_mb, note=note_common,
                         label=L("SSD speed without the Windows cache (DiskSpd)", "Velocidade do SSD sem o cache do Windows (DiskSpd)"))
                return r
        except Exception:
            log_exc("bench: diskspd")
    if IS_WIN:
        try:
            r = _bench_disk_unbuffered(folder, file_mb=file_mb)
            r.update(method="unbuffered", drive=drive, file_mb=file_mb, note=note_common,
                     label=L("SSD speed without the Windows cache (VOLT unbuffered read)",
                             "Velocidade do SSD sem o cache do Windows (leitura sem cache do VOLT)"))
            return r
        except Exception:
            log_exc("bench: unbuffered disk test")
    r = _bench_disk_cached(folder)
    r.update(method="cached", drive=drive, file_mb=128,
             label=L("cached: this is mostly RAM (Windows file cache), not the SSD",
                     "em cache: isto é principalmente RAM (cache de arquivos do Windows), não o SSD"),
             note=note_common)
    return r


def _bench_sleep_dist(fn, n=100):
    vals = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        vals.append((time.perf_counter() - t0) * 1000.0)
    s = sorted(vals)
    return {"p50_ms": round(_bench_pct(s, 0.5), 3), "p99_ms": round(_bench_pct(s, 0.99), 3), "n": n}


def _bench_timer_test(n=100):
    res = {"python": sys.version.split()[0]}
    try:
        res["resolution"] = timer_resolution_query()
    except Exception:
        res["resolution"] = None
    res["sleep1_python"] = _bench_sleep_dist(lambda: time.sleep(0.001), n)
    res["sleep1_python_p99_ms"] = res["sleep1_python"]["p99_ms"]
    if IS_WIN:
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            winmm = ctypes.WinDLL("winmm")
            k32.Sleep.argtypes = [ctypes.c_uint32]
            res["sleep1_default"] = _bench_sleep_dist(lambda: k32.Sleep(1), max(20, n // 2))
            # opt this process out of timer-resolution throttling (the backend owns no visible window)
            try:
                state = struct.pack("<III", 1, 0x4, 0)            # PROCESS_POWER_THROTTLING_STATE, IGNORE_TIMER_RESOLUTION
                sbuf = ctypes.create_string_buffer(state, 12)
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                k32.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
                k32.SetProcessInformation(k32.GetCurrentProcess(), 4, sbuf, 12)
            except Exception:
                pass
            winmm.timeBeginPeriod(1)
            try:
                res["sleep1_tbp"] = _bench_sleep_dist(lambda: k32.Sleep(1), n)
            finally:
                winmm.timeEndPeriod(1)
            k32.CreateWaitableTimerExW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
            k32.CreateWaitableTimerExW.restype = ctypes.c_void_p
            k32.SetWaitableTimer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong), ctypes.c_int32,
                                             ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            ht = k32.CreateWaitableTimerExW(None, None, 0x2, 0x1F0003)     # CREATE_WAITABLE_TIMER_HIGH_RESOLUTION
            if ht:
                due = ctypes.c_longlong(-10000)                           # 1 ms, relative, 100 ns units

                def hr():
                    k32.SetWaitableTimer(ht, ctypes.byref(due), 0, None, None, 0)
                    k32.WaitForSingleObject(ht, 0xFFFFFFFF)
                try:
                    res["hr_timer"] = _bench_sleep_dist(hr, n)
                finally:
                    k32.CloseHandle(ht)
        except Exception:
            log_exc("bench: timer probe")
    res["note"] = L("These numbers describe VOLT's own process. Games ask Windows for their own timer resolution, so the "
                    "global timer tweak has about no effect on them.",
                    "Estes números descrevem o próprio processo do VOLT. Os jogos pedem a própria resolução de timer ao "
                    "Windows, então o ajuste global de timer quase não muda nada neles.")
    return res


def _bench_demo_synthetic():
    return {
        "cpu": {"threads": 16, "python": "3.12.4", "zlib": "1.2.13", "sha256_1t_mbs": 1948.6, "sha256_nt_mbs": 11820.4,
                "zlib_1t_mbs": 182.3, "zlib_nt_mbs": 1251.7, "scaling": 6.07, "numpy_gflops": 318.5},
        "memory": {"copy_1t_gbs": 11.4, "copy_nt_gbs": 38.6, "threads": 8, "buffer_mb": 256},
        "disk": {"method": "unbuffered", "drive": "C:", "file_mb": 512, "seq_write_mbs": 1488.2, "seq_read_mbs": 1932.5,
                 "rnd4k_q1_iops": 11630, "rnd4k_q1_p50_us": 78.4, "rnd4k_q1_p99_us": 182.9},
        "timer": {"python": "3.12.4", "resolution": {"min_ms": 0.5, "max_ms": 15.625, "cur_ms": 15.625},
                  "sleep1_python": {"p50_ms": 1.071, "p99_ms": 1.394, "n": 100}, "sleep1_python_p99_ms": 1.394,
                  "sleep1_default": {"p50_ms": 15.62, "p99_ms": 16.208, "n": 50},
                  "sleep1_tbp": {"p50_ms": 1.951, "p99_ms": 2.204, "n": 100},
                  "hr_timer": {"p50_ms": 1.058, "p99_ms": 1.312, "n": 100}},
    }


def bench_synthetic(job, parts=None, quick=False):
    parts = [p for p in (parts or ["cpu", "memory", "disk", "timer"]) if p in ("cpu", "memory", "disk", "timer")]
    out = {}
    sim = DEMO
    demo = _bench_demo_synthetic() if sim else None
    steps = len(parts) or 1
    for i, part in enumerate(parts):
        if job_cancelled(job):
            break
        job_progress(job, 5 + 90 * i / steps, {"cpu": L("CPU (native code, all threads)", "CPU (código nativo, todas as threads)"),
                                               "memory": L("Memory copy", "Cópia de memória"),
                                               "disk": L("Disk without cache", "Disco sem cache"),
                                               "timer": L("Timer precision", "Precisão do timer")}[part])
        try:
            if sim:
                time.sleep(0.02)
                out[part] = copy.deepcopy(demo[part])
            elif part == "cpu":
                out[part] = _bench_cpu_test(1.5 if quick else 3.0)
            elif part == "memory":
                out[part] = _bench_memory_test(64 if quick else 256, 3 if quick else 5)
            elif part == "disk":
                out[part] = _bench_disk_test(256 if quick else 512)
            elif part == "timer":
                out[part] = _bench_timer_test(40 if quick else 100)
        except Exception as e:
            log_exc("bench: synthetic %s" % part)
            out[part] = {"error": L("Test failed: %s" % e, "O teste falhou: %s" % e)}
    if "cpu" in out and "error" not in out["cpu"]:
        out["cpu"]["label"] = L("Native-code throughput (hashlib SHA-256 / zlib): compare only on this PC with the same Python.",
                                "Vazão de código nativo (hashlib SHA-256 / zlib): compare só neste PC e com o mesmo Python.")
    if "memory" in out and "error" not in out["memory"]:
        out["memory"]["label"] = BENCH_LABELS["memory"]
        try:
            hw = hw_detect() or {}
            mts = safe_float(hw.get("ram_mts"))
            if mts:
                out["memory"]["theoretical_gbs"] = round(mts * 8 * (2 if hw.get("ram_dual_channel", True) else 1) / 1000.0, 1)
        except Exception:
            pass
    run = {"id": _bench_id("s"), "type": "synthetic", "label": L("Quick test", "Teste rápido")["pt"], "when": now_iso(),
           "game": None, "metrics": {}, "synthetic": out, "conditions": bench_conditions(),
           "state_snapshot": _bench_state_snapshot(), "simulated": sim, "verified": True,
           "notes": [L("No total score on purpose: each number has its own unit. Compare only on this PC, same Python, same "
                       "power state.",
                       "Sem nota total de propósito: cada número tem a sua unidade. Compare só neste PC, mesmo Python e "
                       "mesmo estado de energia.")]}
    bench_run_save(run)
    job_progress(job, 100, L("Done", "Pronto"))
    return run


# ---------------------------------------------------------------------------
# Tune Lab A/B
# ---------------------------------------------------------------------------

class _BenchCpuLoad(object):
    """Continuous CPU load that never stops between runs (one steady thermal state). numpy BLAS when present,
    else hashlib SHA-256 on all logical CPUs (both release the GIL)."""

    def __init__(self):
        self.threads = os.cpu_count() or 4
        self.counts = [0] * self.threads
        self.stop_evt = threading.Event()
        self.ths = []
        self.use_numpy = HAVE_NUMPY
        if self.use_numpy:
            self.metric = L("CPU steady load (numpy BLAS), GFLOPS: a proxy, not FPS",
                            "Carga contínua de CPU (numpy BLAS), GFLOPS: um indicador, não é FPS")
            self.unit = "GFLOPS"
        else:
            self.metric = L("CPU steady load (SHA-256, all threads), MB/s: a proxy, not FPS",
                            "Carga contínua de CPU (SHA-256, todas as threads), MB/s: um indicador, não é FPS")
            self.unit = "MB/s"

    def _work(self, i):
        if self.use_numpy:
            n = 768
            a = np.random.rand(n, n)
            b = np.random.rand(n, n)
            fl = 2.0 * n ** 3
            while not self.stop_evt.is_set():
                a.dot(b)
                self.counts[i] += fl
        else:
            blob = os.urandom(1 << 20)
            while not self.stop_evt.is_set():
                hashlib.sha256(blob).digest()
                self.counts[i] += len(blob)

    def start(self):
        n = 1 if self.use_numpy else self.threads       # one numpy thread drives the multi-threaded BLAS
        self.counts = [0] * n
        self.ths = [threading.Thread(target=self._work, args=(i,), daemon=True, name="volt-lab-load") for i in range(n)]
        for t in self.ths:
            t.start()

    def measure(self, job, seconds):
        c0 = sum(self.counts)
        t0 = time.perf_counter()
        end = t0 + seconds
        while time.perf_counter() < end:
            if job_cancelled(job):
                return None
            time.sleep(min(0.25, max(0.0, end - time.perf_counter())))
        dt = time.perf_counter() - t0
        v = (sum(self.counts) - c0) / dt
        return round(v / 1e9, 3) if self.use_numpy else round(v / 1e6, 2)

    def stop(self):
        self.stop_evt.set()
        for t in self.ths:
            t.join(5)


def _bench_wait(job, seconds, msg_fn=None, pct=None, evt=None):
    """Sleep in small steps; returns False if cancelled. evt (threading.Event) ends the wait early."""
    end = time.time() + seconds
    last = -1
    while time.time() < end:
        if job_cancelled(job):
            return False
        if evt is not None and evt.is_set():
            evt.clear()
            return True
        left = int(math.ceil(end - time.time()))
        if msg_fn and left != last:
            job_progress(job, pct, msg_fn(left))
            last = left
        time.sleep(0.25)
    return True


def _bench_cat_state(target):
    try:
        it = cat_get(target)
    except Exception:
        return None
    it = it or {}
    return it.get("state_simple") or it.get("state")


def _bench_set_arm(job, target, arm_on, enforce):
    """Switch the catalog item through the journaled engine (cat_apply / cat_revert) and read it back."""
    try:
        if arm_on:
            cat_apply(None, [target])
        else:
            cat_revert(None, [target])
    except NameError:
        if enforce:
            raise ApiError(500, L("The tweak engine is not available.", "O motor de ajustes não está disponível."))
        return True
    except ApiError:
        raise
    except Exception as e:
        log_exc("lab: switch %s" % target)
        if enforce:
            raise ApiError(500, _bench_Lv("Could not switch %s.", "Não consegui alternar %s.", target), detail=str(e))
    state = _bench_cat_state(target)
    want = "on" if arm_on else "off"
    if state != want:
        log("lab: %s read back as %s, wanted %s" % (target, state, want), level="warn" if enforce else "info")
        if enforce:
            raise ApiError(409, _bench_Lv("After switching, Windows reports %s as '%s' (wanted '%s'). VOLT can only compare items "
                                          "it can turn on and off itself, so the test stopped without guessing.",
                                          "Depois de alternar, o Windows mostra %s como '%s' (queria '%s'). O VOLT só compara itens "
                                          "que ele mesmo consegue ligar e desligar, então o teste parou sem chutar.",
                                          target, state, want))
    return True


def _bench_lab_demo_value(rng, base, effect_pct, arm, t_idx, cv=0.8):
    drift = 1.0 - 0.0008 * t_idx
    eff = (1.0 + effect_pct / 100.0) if arm == "B" else 1.0
    return round(base * eff * drift * (1.0 + rng.gauss(0, cv / 100.0)), 3)


def lab_ab(job, target, workload="cpu", rounds=None, warmup_s=180, run_s=None, settle_s=None, aa_runs=None, pid=None,
           process=None, mde_pct=2.0, prompt_s=20, max_rounds=8):
    """Tune Lab: A = item off (baseline), B = item on. Warm-up, A/A noise runs, ABBA/BAAB blocks, run = unit,
    bootstrap CI, verdict. target 'noise' measures only the noise of the test (no change)."""
    workload = workload if workload in ("cpu", "combo", "game") else "cpu"
    noise_only = target in ("noise", "aa", None, "")
    simulate = DEMO or not IS_WIN
    enforce = not (DEMO or DRY_RUN)
    item = None
    if not noise_only:
        try:
            item = cat_get(target)
        except NameError:
            item = {"id": target, "name": L(target), "state": "off"} if simulate else None
        except Exception:
            item = None
        if not item:
            raise ApiError(404, _bench_Lv("Unknown catalog item: %s", "Item do catálogo desconhecido: %s", target))
        if item.get("reboot"):
            raise ApiError(400, L("This item only takes effect after a reboot, so it cannot be switched during one test session.",
                                  "Este item só vale depois de reiniciar, então não dá para alternar dentro de uma sessão de teste."))
        if item.get("applicable") is False:
            raise ApiError(400, item.get("why_not") or L("Not applicable on this PC.", "Não se aplica a este PC."))
    run_s = float(run_s or (60 if workload == "game" else 30))
    settle_s = float(settle_s if settle_s is not None else (0 if workload == "game" else 20))
    warmup_s = float(clamp(safe_float(warmup_s, 180) or 0, 0, 900))
    aa_runs = int(aa_runs or (3 if workload == "game" else 5))
    max_rounds = int(min(max_rounds, 4 if workload == "game" else 8))
    started_at = time.time()
    conditions = bench_conditions()
    notes = []
    if conditions.get("on_ac") is False:
        notes.append(L("Measured on battery: results do not represent playing on AC power.",
                       "Medido na bateria: o resultado não representa jogar na tomada."))
    try:
        bg = background_snapshot(seconds=3) if not simulate else {"cpu_total": 2.1}
        conditions["background_cpu_pct"] = (bg or {}).get("cpu_total")
        if (safe_float(conditions["background_cpu_pct"], 0) or 0) > 5:
            notes.append(_bench_Lv("Background CPU was %s%% before starting (above 5%%): expect more noise.",
                                   "A CPU em segundo plano estava em %s%% antes de começar (acima de 5%%): espere mais ruído.",
                                   float(conditions["background_cpu_pct"])))
    except Exception:
        pass
    # workload
    combo_fn = globals().get("stress_ab_measure")
    load = None
    metric = L("Average FPS in the game (PresentMon)", "FPS médio no jogo (PresentMon)")
    unit = "fps"
    game_pid, game_name = None, None
    if workload == "game":
        game_pid, game_name = _bench_resolve_target(pid, process)
        notes.append(L("In-game A/B: items that only take effect when the game starts (GPU preference, fullscreen "
                       "optimizations) need the game restarted between configurations; VOLT does not restart it for you.",
                       "A/B no jogo: itens que só valem quando o jogo abre (preferência de GPU, otimizações de tela cheia) "
                       "precisam do jogo reiniciado entre as configurações; o VOLT não reinicia o jogo por você."))
    elif workload == "combo" and combo_fn is None:
        notes.append(L("Combined CPU+GPU load is not available in this build: used the steady CPU load instead.",
                       "Carga combinada CPU+GPU não está disponível nesta versão: usei a carga contínua de CPU."))
        workload = "cpu"
    if workload == "cpu":
        load = _BenchCpuLoad()
        metric, unit = load.metric, load.unit
    elif workload == "combo":
        metric = L("CPU+GPU combined load score", "Pontuação da carga combinada CPU+GPU")
        unit = "score"
    rng = random.Random(int(hashlib.md5(str(target).encode("utf-8")).hexdigest()[:8], 16))
    demo_effect = 0.0
    if simulate and item:
        exp = item.get("expected") or {}
        lo_e, hi_e = safe_float(exp.get("low"), 0) or 0, safe_float(exp.get("high"), 0) or 0
        demo_effect = 0.5 * (lo_e + hi_e) * 0.6
    demo_base = {"cpu": 318.5 if HAVE_NUMPY else 11820.0, "combo": 1000.0, "game": 212.0}[workload]
    t_idx = [0]
    per_run_extra = {}

    def measure(arm, label_l, pct):
        """One run -> value (None if cancelled)."""
        t_idx[0] += 1
        if workload == "game":
            evt = _BENCH_CONTINUE.setdefault(job["id"], threading.Event()) if job else None
            ok = _bench_wait(job, prompt_s, lambda left: _bench_Lv(
                "%s. Go back to the game and repeat the SAME scene. Capture starts in %s s (or press Continue).",
                "%s. Volte ao jogo e repita a MESMA cena. A captura começa em %s s (ou aperte Continuar).", label_l, left),
                pct, evt) if not simulate else True
            if not ok:
                return None
            parsed, trace, raw, _ser = _bench_capture_once(job, game_pid, game_name, int(run_s), delay=0, pct0=pct, pct1=pct,
                                                           demo_effect=demo_effect if arm == "B" else 0.0,
                                                           demo_seed=rng.randrange(1 << 30))
            m = bench_frame_metrics(trace["frametimes"], gpubusy=trace.get("gpubusy"))
            if not m.get("ok"):
                return None
            per_run_extra[t_idx[0]] = {"p1_low": m.get("p1_low"), "raw": raw}
            return m["avg_fps"]
        if simulate:
            time.sleep(0.005)
            return _bench_lab_demo_value(rng, demo_base, demo_effect, arm, t_idx[0])
        if workload == "combo":
            r = combo_fn(job, run_s) or {}
            return safe_float(r.get("value"))
        return load.measure(job, run_s)

    n_aa = aa_runs
    est_rounds = int(rounds) if rounds else 3
    eta = warmup_s + n_aa * run_s + est_rounds * 4 * run_s + est_rounds * 2 * settle_s
    job_progress(job, 1, _bench_Lv("Tune Lab: about %s min (warm-up %s s, A/A noise %s runs, then interleaved A B B A blocks).",
                                   "Tune Lab: cerca de %s min (aquecimento de %s s, ruído A/A com %s execuções, depois blocos "
                                   "intercalados A B B A).", int(math.ceil(eta / 60.0)), int(warmup_s), n_aa))
    started_sensors = _bench_sensors_start() if not simulate else False
    original_state = _bench_cat_state(target) if item else None
    cur_on = None
    runs = []
    aa_vals = []
    cancelled = False
    result = None
    off_l, on_l = L("off", "desligado"), L("on", "ligado")
    try:
        if load:
            load.start()
        if item:
            _bench_set_arm(job, target, False, enforce)
            cur_on = False
        # warm-up (steady state: the turbo window on his CPU ends after about 45 s)
        if warmup_s > 0 and not simulate:
            if workload == "game":
                msg = lambda left: _bench_Lv("Warm-up: keep playing the same scene. %s s left.",
                                             "Aquecimento: continue jogando a mesma cena. Faltam %s s.", left)
            else:
                msg = lambda left: _bench_Lv("Warm-up under load until the CPU settles: %s s left.",
                                             "Aquecimento com carga até a CPU estabilizar: faltam %s s.", left)
            if not _bench_wait(job, warmup_s, msg, 3):
                cancelled = True
        # A/A noise
        for i in range(n_aa if not cancelled else 0):
            v = measure("A", _bench_Lv("Noise run %s/%s (no change)", "Execução de ruído %s/%s (sem mudança)", i + 1, n_aa),
                        5 + 20 * i / max(1, n_aa))
            if v is None:
                cancelled = job_cancelled(job)
                if cancelled:
                    break
                continue
            aa_vals.append(v)
            job_progress(job, 5 + 20 * (i + 1) / max(1, n_aa), _bench_Lv("Noise run %s/%s: %s %s",
                                                                          "Execução de ruído %s/%s: %s %s", i + 1, n_aa,
                                                                          (v, 2), unit))
        noise_cv = bench_cv(aa_vals)
        if noise_only:
            noise = max(0.0, noise_cv or 0.0)
            result = {"id": _bench_id("ab"), "target": "noise", "workload": workload, "metric": metric, "unit": unit,
                      "runs": [{"arm": "A", "value": v} for v in aa_vals], "noise_pct": _bench_r(noise_cv, 2),
                      "runs_needed_2pct": bench_runs_needed(max(0.3, noise), mde_pct),
                      "verdict": "noise_only", "when": now_iso(), "conditions": conditions, "notes": notes,
                      "simulated": simulate, "cancelled": cancelled}
            result["verdict_text"] = _bench_Lv("Noise of this test: ±%s%% between identical runs. To see a %s%% effect you need "
                                               "about %s runs per side.",
                                               "Ruído deste teste: ±%s%% entre execuções idênticas. Para enxergar um efeito de %s%% "
                                               "precisa de cerca de %s execuções por lado.", (noise, 2), (mde_pct, 1),
                                               result["runs_needed_2pct"])
            _bench_ab_save(result)
            return result
        n_req = bench_runs_needed(max(0.3, noise_cv or 1.0), mde_pct) or 6
        if not rounds:
            rounds = int(clamp(int(math.ceil(n_req / 2.0)), 2, max_rounds))
        rounds = int(clamp(int(rounds), 1, 12))
        if n_req > rounds * 2:
            notes.append(_bench_Lv("With this test's noise (±%s%%) a %s%% effect needs about %s runs per side; this session does "
                                   "%s, so small effects may stay inconclusive.",
                                   "Com o ruído deste teste (±%s%%) um efeito de %s%% precisa de cerca de %s execuções por lado; "
                                   "esta sessão faz %s, então efeitos pequenos podem ficar inconclusivos.",
                                   (noise_cv or 0.0, 2), (mde_pct, 1), n_req, rounds * 2))
        total_runs = rounds * 4
        k = 0
        for blk in range(rounds if not cancelled else 0):
            order = "ABBA" if blk % 2 == 0 else "BAAB"
            for arm in order:
                if job_cancelled(job):
                    cancelled = True
                    break
                want_on = arm == "B"
                pct = 25 + 70 * k / float(total_runs)
                if cur_on is not want_on and item:
                    job_progress(job, pct, _bench_Lv("Switching to %s (%s)", "Mudando para %s (%s)", arm, on_l if want_on else off_l))
                    _bench_set_arm(job, target, want_on, enforce)
                    cur_on = want_on
                    if settle_s > 0 and not simulate:
                        if not _bench_wait(job, settle_s, lambda left: _bench_Lv("Settling after the switch: %s s",
                                                                                  "Estabilizando depois da troca: %s s", left), pct):
                            cancelled = True
                            break
                t_run = time.time()
                lab = _bench_Lv("Run %s/%s, config %s (%s)", "Execução %s/%s, configuração %s (%s)", k + 1, total_runs, arm,
                                on_l if want_on else off_l)
                job_progress(job, pct, lab)
                v = measure(arm, lab, pct)
                rec = {"arm": arm, "value": v, "block": blk, "t": round(time.time() - started_at, 1), "start": t_run,
                       "end": time.time()}
                rec.update({kk: vv for kk, vv in (per_run_extra.get(t_idx[0]) or {}).items() if kk != "raw"})
                try:
                    if conditions.get("on_ac") and not simulate and (power_source() or {}).get("on_ac") is False:
                        rec["dropped"] = "ac_lost"
                except Exception:
                    pass
                if v is None and not job_cancelled(job):
                    rec["dropped"] = "no_value"
                runs.append(rec)
                k += 1
            if cancelled:
                break
            # sequential stop once enough runs and a clear decision
            a = [r["value"] for r in runs if r["arm"] == "A" and r["value"] is not None and not r.get("dropped")]
            b = [r["value"] for r in runs if r["arm"] == "B" and r["value"] is not None and not r.get("dropped")]
            if min(len(a), len(b)) >= max(4, n_req) and blk < rounds - 1:
                e, lo, hi = bench_bootstrap_ci(a, b, reps=2000)
                vd = bench_verdict(e, lo, hi, noise_cv or 0.0, len(a), len(b), mde_pct)[0]
                if vd in ("gain", "loss", "no_effect"):
                    notes.append(_bench_Lv("Stopped early after %s blocks: the result was already clear.",
                                           "Parei antes, depois de %s blocos: o resultado já estava claro.", blk + 1))
                    break
        # hiccup gate: a run below half of the median is a workload glitch, not a config effect
        vals = [r["value"] for r in runs if r["value"] is not None and not r.get("dropped")]
        if vals:
            med = sorted(vals)[len(vals) // 2]
            for r in runs:
                if r["value"] is not None and not r.get("dropped") and r["value"] < 0.5 * med:
                    r["dropped"] = "hiccup"
        a = [r["value"] for r in runs if r["arm"] == "A" and r["value"] is not None and not r.get("dropped")]
        b = [r["value"] for r in runs if r["arm"] == "B" and r["value"] is not None and not r.get("dropped")]
        pooled = None
        if len(a) >= 2 and len(b) >= 2:
            pooled = math.sqrt(((bench_cv(a) or 0) ** 2 + (bench_cv(b) or 0) ** 2) / 2.0)
        use_aa = noise_cv is not None and len(aa_vals) >= 3
        noise = noise_cv if use_aa else pooled
        est, lo, hi = bench_bootstrap_ci(a, b)
        verdict, vtext, more = bench_verdict(est, lo, hi, noise or 0.0, len(a), len(b), mde_pct)
        if cancelled:
            verdict = "inconclusive"
            vtext = L("Cancelled before the end: inconclusive.", "Cancelado antes do fim: inconclusivo.")
        sens = {}
        if started_sensors:
            series = _bench_sensors_stop(started_sensors)
            started_sensors = False
            for arm in ("A", "B"):
                spans = [(r["start"], r["end"]) for r in runs if r["arm"] == arm]
                sel = [s for s in series if isinstance(s.get("t"), (int, float)) and any(t0 <= s["t"] <= t1 for t0, t1 in spans)]
                sens[arm] = _bench_sensor_summary(sel)
        result = {"id": _bench_id("ab"), "target": target, "target_name": (item or {}).get("name"),
                  "param": (item or {}).get("param"), "workload": workload, "metric": metric, "unit": unit,
                  "a_label": off_l, "b_label": on_l,
                  "runs": [{kk: vv for kk, vv in r.items() if kk not in ("start", "end")} for r in runs],
                  "aa_runs": aa_vals, "n_a": len(a), "n_b": len(b), "mean_a": _bench_r(_bench_mean(a), 3),
                  "mean_b": _bench_r(_bench_mean(b), 3), "delta_pct": _bench_r(est, 2), "ci_low": _bench_r(lo, 2),
                  "ci_high": _bench_r(hi, 2), "noise_pct": _bench_r(noise, 2), "noise_source": "aa" if use_aa else "pooled",
                  "runs_needed": n_req, "more_runs_needed": more, "verdict": verdict, "verdict_text": vtext,
                  "method": L("Tune Lab: %d s warm-up, A/A noise (%d runs), interleaved ABBA/BAAB blocks of %d s runs, "
                              "%d s settle after each switch, 95%% bootstrap CI over runs" % (warmup_s, len(aa_vals), run_s, settle_s),
                              "Tune Lab: %d s de aquecimento, ruído A/A (%d execuções), blocos intercalados ABBA/BAAB com "
                              "execuções de %d s, %d s de estabilização a cada troca, IC 95%% bootstrap sobre as execuções"
                              % (warmup_s, len(aa_vals), run_s, settle_s)),
                  "sensors_by_arm": sens, "when": now_iso(), "took_s": round(time.time() - started_at, 1),
                  "conditions": conditions, "notes": notes, "simulated": simulate, "cancelled": cancelled,
                  "label": "measured" if not simulate else "simulated"}
        _bench_ab_save(result)
        if not cancelled:
            measured = {"metric": metric, "unit": unit, "delta_pct": result["delta_pct"], "ci_low": result["ci_low"],
                        "ci_high": result["ci_high"], "n": min(len(a), len(b)), "when": result["when"],
                        "method": result["method"], "verdict": verdict, "verdict_text": vtext, "noise_pct": result["noise_pct"],
                        "workload": workload, "ab_id": result["id"], "simulated": simulate}
            try:
                cat_record_measurement(target, measured)
            except NameError:
                log("lab: cat_record_measurement not available", level="warn")
            except Exception:
                log_exc("lab: record measurement")
        return result
    finally:
        try:
            if load:
                load.stop()
        except Exception:
            pass
        if started_sensors:
            _bench_sensors_stop(started_sensors)
        if item and original_state in ("on", "off"):
            now_state = _bench_cat_state(target)
            if now_state != original_state and (now_state is not None or cur_on is not None):
                try:
                    _bench_set_arm(job, target, original_state == "on", False)
                    log("lab: restored %s to %s" % (target, original_state))
                except Exception:
                    log_exc("lab: restore %s" % target)
        if job:
            _BENCH_CONTINUE.pop(job.get("id"), None)


# ---------------------------------------------------------------------------
# Demo seed (screenshots, tests): values mirror his laptop
# ---------------------------------------------------------------------------

def _bench_demo_seed():
    with _BENCH_LOCK:
        if os.path.exists(BENCH_RUNS_FILE):
            return
        write_json(BENCH_RUNS_FILE, [])
    try:
        for seed, eff, lab in ((11, 0.0, "CS2 de_mirage (antes)"), (12, 6.5, "CS2 de_mirage (monitor no HDMI)")):
            ft = _bench_demo_trace(seconds=60, seed=seed, effect_pct=eff)
            path = os.path.join(BENCH_RAW_DIR, "demo_%d.csv" % seed)
            os.makedirs(BENCH_RAW_DIR, exist_ok=True)
            _bench_write_demo_csv(path, ft)
            parsed = bench_parse_file(path)
            if parsed.get("ok"):
                run, ser = _bench_build_run("capture", parsed, parsed["traces"][0], label=lab, game="cs2.exe",
                                            raw_file=path, extra={"simulated": True})
                bench_run_save(run, ser)
        demo = _bench_demo_synthetic()
        bench_run_save({"id": _bench_id("s"), "type": "synthetic", "label": "Teste rápido", "when": now_iso(), "metrics": {},
                        "synthetic": demo, "conditions": bench_conditions(), "simulated": True, "verified": True})
    except Exception:
        log_exc("bench: demo seed")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _bench_body(req):
    b = getattr(req, "body", None)
    return b if isinstance(b, dict) else {}


@route("POST", "/api/bench/synthetic")
def bench_api_synthetic(req):
    b = _bench_body(req)
    parts = b.get("parts") if isinstance(b.get("parts"), list) else None
    j = job_submit("bench_synthetic", L("Quick test", "Teste rápido"), bench_synthetic, parts, bool(b.get("quick")))
    return j


@route("GET", "/api/bench/processes")
def bench_api_processes(req):
    return {"processes": bench_processes(), "presentmon": tools_find("presentmon"),
            "simulated": bool(DEMO or not IS_WIN)}


@route("POST", "/api/bench/capture")
def bench_api_capture(req):
    b = _bench_body(req)
    pid = safe_int(b.get("pid"))
    process = b.get("process") or None
    if not pid and not process:
        raise ApiError(400, L("Choose a game process to capture.", "Escolha o processo do jogo para capturar."))
    if not (DEMO or not IS_WIN) and not tools_find("presentmon"):
        raise ApiError(400, L("PresentMon was not found. Download PresentMon-2.6.0-x64.exe and put it in VOLT's tools folder.",
                              "PresentMon não foi encontrado. Baixe o PresentMon-2.6.0-x64.exe e coloque na pasta tools do VOLT."),
                       detail=(tools_get("presentmon") or {}).get("url", ""))
    j = job_submit("bench_capture", L("Game capture", "Captura de jogo"), bench_capture, pid, process,
                   safe_int(b.get("seconds"), 60), b.get("label"), safe_int(b.get("delay"), 3),
                   safe_float(b.get("trim_s"), 0.0) or 0.0)
    return j


@route("POST", "/api/bench/ab")
def bench_api_ab(req):
    b = _bench_body(req)
    target = str(b.get("target") or "noise")
    workload = str(b.get("workload") or "cpu")
    if workload == "game" and not (DEMO or not IS_WIN) and not tools_find("presentmon"):
        raise ApiError(400, L("In-game Tune Lab needs PresentMon. Download PresentMon-2.6.0-x64.exe into VOLT's tools folder.",
                              "O Tune Lab no jogo precisa do PresentMon. Baixe o PresentMon-2.6.0-x64.exe para a pasta tools do VOLT."))
    title = _bench_Lv("Tune Lab: %s", "Tune Lab: %s", target)
    j = job_submit("lab_ab", title, lab_ab, target, workload, safe_int(b.get("rounds")),
                   safe_float(b.get("warmup_s"), 180.0), safe_float(b.get("run_s")), safe_float(b.get("settle_s")),
                   safe_int(b.get("aa_runs")), safe_int(b.get("pid")), b.get("process") or None,
                   safe_float(b.get("mde_pct"), 2.0) or 2.0, safe_int(b.get("prompt_s"), 20) or 20)
    return j


@route("POST", "/api/bench/ab/continue")
def bench_api_ab_continue(req):
    jid = str(_bench_body(req).get("job") or "")
    evt = _BENCH_CONTINUE.get(jid)
    if not evt:
        return {"ok": False}
    evt.set()
    return {"ok": True}


@route("GET", "/api/bench/ab/results")
def bench_api_ab_results(req):
    return {"results": bench_ab_results()}


@route("GET", "/api/bench/runs")
def bench_api_runs(req):
    q = getattr(req, "query", None) or {}
    return {"runs": bench_runs_list(limit=safe_int(q.get("limit"), 200) or 200, kind=q.get("type") or None)}


@route("GET", "/api/bench/runs/<id>")
def bench_api_run(req):
    r = bench_run_get(req.params.get("id"))
    if not r:
        raise ApiError(404, L("Run not found.", "Execução não encontrada."))
    return r


@route("POST", "/api/bench/runs/delete")
def bench_api_run_delete(req):
    return {"ok": bench_run_delete(str(_bench_body(req).get("id") or ""))}


@route("GET", "/api/bench/compare")
def bench_api_compare(req):
    q = getattr(req, "query", None) or {}
    return bench_compare(q.get("a"), q.get("b"))


@route("POST", "/api/bench/import")
def bench_api_import(req):
    b = _bench_body(req)
    return bench_import(b.get("path"), label=b.get("label"), trim_s=safe_float(b.get("trim_s"), 0.0) or 0.0)


@route("GET", "/api/bench/importable")
def bench_api_importable(req):
    return {"files": bench_importable(), "roots": bench_import_roots(), "inbox": BENCH_INBOX_DIR}


@route("POST", "/api/bench/manual")
def bench_api_manual(req):
    b = _bench_body(req)
    return bench_manual(b.get("label"), b.get("avg_fps"), b.get("p1_low"), b.get("game"))


