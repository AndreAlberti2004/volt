# ===========================================================================
# MODULE 82_sessions.py
# ===========================================================================
# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# 82_sessions: recorded gaming sessions and their statistics.
#  - Files: volt_data/sessions/<id>.jsonl (1 sample/s, written by the overlay runtime or by VOLT itself) and
#    <id>.meta.json (start/end, game, frame-time histogram in 0.1 ms bins for exact 1% / 0.1% lows).
#    <id>.sum.json caches the list row (keyed by the files' size and mtime).
#  - Demo: sessions live in volt_data/sessions_demo (never mixed with real ones); 3 believable sessions are
#    generated deterministically (Deadlock, CS2, Rocket League on his OMEN 16 / RTX 4060 Laptop).
#  - Stats follow the contract: fps, frametime, cpu, gpu, ram, throttle, time_above, series (<= 600 points),
#    findings in PT and EN with concrete numbers.
# ---------------------------------------------------------------------------

SESSIONS_DIR = os.path.join(DATA_DIR, "sessions_demo" if DEMO else "sessions")
SESSIONS_MAX_POINTS = 600
_SES_ID_RX = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
_SES_LOCK = threading.RLock()
_SES = {"rec": None, "seeded": False}
# NVML clock event bits counted as throttling (sw_power_cap is reported, but on a laptop it is the normal limit)
_SES_GPU_THROTTLE_BITS = 0x8 | 0x20 | 0x40 | 0x80
_SES_SERIES_KEYS = ("fps", "fps_1low_window", "ft_p99", "cpu_util", "cpu_temp", "cpu_clock", "cpu_power", "gpu_util",
                    "gpu_temp", "gpu_clock", "gpu_power", "vram", "ram", "latency")
_SES_SERIES_AGG = {"fps_1low_window": "min", "ft_p99": "max"}   # keep dips and spikes visible after downsampling


def _ses_path(sid, ext):
    sid = str(sid or "")
    if not _SES_ID_RX.match(sid) or sid.startswith("."):
        raise ApiError(400, L("Invalid session id.", "Id de sessão inválido."))
    return os.path.join(SESSIONS_DIR, sid + ext)


def _ses_num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _ses_r(v, nd=1):
    return round(v, nd) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _ses_mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def _ses_max(vals):
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def _ses_hist_pct(hist, bin_ms, n, p):
    """Percentile (0..100) of frame times from a sparse {bin_index: count} histogram (bin centers)."""
    if not hist or not n:
        return None
    target = (p / 100.0) * n
    acc = 0
    keys = sorted(hist, key=lambda x: int(x))
    for k in keys:
        acc += hist[k]
        if acc >= target:
            return (int(k) + 0.5) * bin_ms
    return (int(keys[-1]) + 0.5) * bin_ms


def _ses_fps_hist(fps_vals):
    if not fps_vals:
        return []
    lo, hi = min(fps_vals), max(fps_vals)
    span = max(1.0, hi - lo)
    step = next((s for s in (1, 2, 5, 10, 20, 25, 50, 100) if span / s <= 24), 200)
    start = int(math.floor(lo / step) * step)
    counts = collections.Counter(int((v - start) // step) for v in fps_vals)
    nb = int((hi - start) // step) + 1
    return [[start + i * step, counts.get(i, 0)] for i in range(nb)]


def session_downsample(t, series, n=SESSIONS_MAX_POINTS):
    """Bucket the series to at most n points: mean per bucket, min for fps_1low_window, max for ft_p99."""
    m = len(t)
    if m <= n:
        return list(t), {k: list(v) for k, v in series.items()}
    size = int(math.ceil(m / float(n)))
    out_t = [t[i] for i in range(0, m, size)]
    out = {}
    for k, vals in series.items():
        agg = _SES_SERIES_AGG.get(k, "mean")
        col = []
        for i in range(0, m, size):
            chunk = [v for v in vals[i:i + size] if v is not None]
            if not chunk:
                col.append(None)
            elif agg == "min":
                col.append(min(chunk))
            elif agg == "max":
                col.append(max(chunk))
            else:
                col.append(round(sum(chunk) / len(chunk), 2))
        out[k] = col
    return out_t, out


def _ses_trim(meta, samples):
    """Samples of the played part: an automatic session ends 60 s after the last frame; those 60 s are dropped."""
    lf = _ses_num((meta or {}).get("last_frame_ts"))
    if lf and (meta or {}).get("source") == "overlay":
        return [s for s in samples if (_ses_num(s.get("ts")) or 0) <= lf + 1.0]
    return samples


def session_stats(meta, samples):
    meta = meta or {}
    samples = _ses_trim(meta, [s for s in samples if isinstance(s, dict)])

    def col(k):
        return [_ses_num(s.get(k)) for s in samples]
    fps = [v for v in col("fps") if v is not None and v > 0]
    frames = [_ses_num(s.get("frames")) for s in samples]
    hist = meta.get("ft_hist") if isinstance(meta.get("ft_hist"), dict) else None
    bin_ms = _ses_num(meta.get("ft_bin_ms")) or 0.1
    n = int(_ses_num(meta.get("frames")) or 0)
    ft_sum = _ses_num(meta.get("ft_sum_ms"))
    exact = bool(hist and n >= 100 and ft_sum)
    if exact:
        avg = n * 1000.0 / ft_sum
        p50, p95, p99, p999 = (_ses_hist_pct(hist, bin_ms, n, p) for p in (50, 95, 99, 99.9))
        ft_max = _ses_num(meta.get("ft_max"))
        lim = max(2.0 * p50, p50 + 4.0)          # global form of 45_bench's stutter rule (2x median and +4 ms)
        stutters = sum(c for k, c in hist.items() if (int(k) + 0.5) * bin_ms > lim)
    else:   # no histogram (sensors-only or recovered session): per-second approximations
        w = [(f, c) for f, c in zip(col("fps"), frames) if f]
        tot = sum(c for _f, c in w if c)
        avg = (sum(f * c for f, c in w if c) / tot) if tot else _ses_mean(fps)
        ftp = [v for v in col("ft_p99") if v]
        p50 = 1000.0 / percentile(fps, 50) if fps else None
        p95 = None
        p99 = percentile(ftp, 50) if ftp else None
        p999 = None
        ft_max = _ses_max(ftp)
        stutters = sum(1 for v in ftp if p50 and v > max(2.0 * p50, p50 + 4.0))
    p1 = (1000.0 / p99) if exact and p99 else percentile([v for v in col("fps_1low_window") if v], 50)
    p01 = (1000.0 / p999) if exact and p999 and n >= 10000 else None
    ts = [x for x in (_ses_num(s.get("ts")) for s in samples) if x is not None]
    dts = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    dt = clamp(percentile(dts, 50) or 1.0, 0.2, 10.0) if dts else 1.0
    ct, gt = col("cpu_temp"), col("gpu_temp")
    reasons = collections.Counter()
    gpu_thr = cpu_thr = n_gpu = n_cpu = gpu_pcap = gpu_therm = 0
    n_util = gpu_bound = 0
    for s in samples:
        u = _ses_num(s.get("gpu_util"))
        if u is not None:
            n_util += 1
            if u >= 90:
                gpu_bound += 1
        m = s.get("gpu_reasons")
        if isinstance(m, int) and not isinstance(m, bool):
            n_gpu += 1
            if m & _SES_GPU_THROTTLE_BITS:
                gpu_thr += 1
            if m & (0x4 | 0x80):
                gpu_pcap += 1
            if m & (0x20 | 0x40):
                gpu_therm += 1
            for b, name in NVSMI_REASON_BITS.items():
                if m & b and name not in ("gpu_idle", "app_clocks", "display_clock"):
                    reasons[name] += 1
        c = _ses_num(s.get("cpu_thr"))
        t = _ses_num(s.get("cpu_temp"))
        if c is not None or t is not None:
            n_cpu += 1
            if (c is not None and c >= 0.5) or (c is None and t is not None and t >= 99):
                cpu_thr += 1
    seconds = _ses_num(meta.get("seconds"))
    if not seconds:
        seconds = int(ts[-1] - ts[0]) + 1 if len(ts) > 1 else len(samples)
    if samples and meta.get("source") == "overlay" and len(ts) > 1:
        seconds = min(seconds, int(round(ts[-1] - ts[0])) + 1)
    fps_stats = {"avg": _ses_r(avg), "p1": _ses_r(p1), "p01": _ses_r(p01), "min": _ses_r(min(fps) if fps else None),
                 "max": _ses_r(max(fps) if fps else None),
                 "stdev": _ses_r(statistics.pstdev(fps) if len(fps) > 1 else None), "hist": _ses_fps_hist(fps),
                 "exact": exact, "frames": n or int(sum(c for c in frames if c) or 0)}
    return {
        "fps": fps_stats,
        "frametime": {"p50": _ses_r(p50, 2), "p95": _ses_r(p95, 2), "p99": _ses_r(p99, 2), "p999": _ses_r(p999, 2),
                      "max": _ses_r(ft_max, 2), "stutters": int(stutters),
                      "stutters_per_min": _ses_r(stutters / max(1.0, seconds / 60.0), 2)},
        "cpu": {"util_avg": _ses_r(_ses_mean(col("cpu_util"))), "util_max": _ses_r(_ses_max(col("cpu_util"))),
                "temp_avg": _ses_r(_ses_mean(ct)), "temp_max": _ses_r(_ses_max(ct)),
                "temp_p95": _ses_r(percentile(ct, 95)), "clock_avg": _ses_r(_ses_mean(col("cpu_clock")), 0),
                "power_avg": _ses_r(_ses_mean(col("cpu_power")))},
        "gpu": {"util_avg": _ses_r(_ses_mean(col("gpu_util"))), "util_max": _ses_r(_ses_max(col("gpu_util"))),
                "temp_avg": _ses_r(_ses_mean(gt)), "temp_max": _ses_r(_ses_max(gt)),
                "power_avg": _ses_r(_ses_mean(col("gpu_power"))), "power_max": _ses_r(_ses_max(col("gpu_power"))),
                "clock_avg": _ses_r(_ses_mean(col("gpu_clock")), 0), "vram_max": _ses_r(_ses_max(col("vram")), 2),
                "bound_pct": _ses_r(100.0 * gpu_bound / n_util) if n_util else None},
        "ram": {"used_max_gb": _ses_r(_ses_max(col("ram")))},
        "throttle": {"gpu_pct": _ses_r(100.0 * gpu_thr / n_gpu) if n_gpu else None,
                     "cpu_pct": _ses_r(100.0 * cpu_thr / n_cpu) if n_cpu else None,
                     "power_pct": _ses_r(100.0 * gpu_pcap / n_gpu) if n_gpu else None,
                     "thermal_pct": _ses_r(100.0 * gpu_therm / n_gpu) if n_gpu else None,
                     "reasons": {k: _ses_r(100.0 * v / n_gpu) for k, v in reasons.most_common()} if n_gpu else {}},
        "time_above": {"cpu_90c_s": int(round(sum(1 for v in ct if v is not None and v >= 90) * dt)),
                       "gpu_85c_s": int(round(sum(1 for v in gt if v is not None and v >= 85) * dt))},
        "seconds": int(seconds), "samples": len(samples),
    }


def session_series(meta, samples, n=SESSIONS_MAX_POINTS):
    samples = _ses_trim(meta, [s for s in samples if isinstance(s, dict)])
    t0 = _ses_num((meta or {}).get("start")) or (_ses_num(samples[0].get("ts")) if samples else 0) or 0
    t = [round((_ses_num(s.get("ts")) or t0) - t0, 1) for s in samples]
    ser = {k: [_ses_num(s.get(k)) for s in samples] for k in _SES_SERIES_KEYS}
    ser = {k: v for k, v in ser.items() if any(x is not None for x in v)}
    t, ser = session_downsample(t, ser, n)
    out = {"t": t}
    out.update(ser)
    return out


def _ses_n(v, nd=0):
    """(en, pt) text of a number; PT gets a decimal comma."""
    s = ("%." + str(nd) + "f") % (v or 0)
    return s, s.replace(".", ",")


def _ses_both(out, sev, en, pt, nums):
    out.append({"sev": sev, "en": en % tuple(a for a, _b in nums), "pt": pt % tuple(b for _a, b in nums)})


def session_findings(st, meta=None):
    out = []
    fps, ft, cpu, gpu, thr, ta = st["fps"], st["frametime"], st["cpu"], st["gpu"], st["throttle"], st["time_above"]
    secs = max(1, st.get("seconds") or 1)
    N = _ses_n
    if fps["avg"] is None:
        out.append({"sev": "warn",
                    "en": "No frames were recorded (PresentMon off or no game in focus): only sensors are shown.",
                    "pt": "Nenhum quadro foi gravado (PresentMon desligado ou nenhum jogo em foco): só os sensores aparecem."})
    else:
        flat = fps["max"] and fps["min"] is not None and fps["max"] - fps["min"] < 6 and fps["avg"] > 30
        if fps["p1"]:
            ratio = fps["p1"] / fps["avg"]
            nums = [N(fps["p1"]), N(100 * ratio), N(fps["avg"])]
            if ratio < 0.4:
                _ses_both(out, "bad", "1%% low %s fps is only %s%% of the %s fps average: heavy frame pacing problems (stutter).",
                          "1%% low de %s fps é só %s%% da média de %s fps: problema sério de ritmo de quadros (travadas).", nums)
            elif ratio < 0.55:
                _ses_both(out, "warn", "1%% low %s fps is %s%% of the %s fps average: noticeable dips in fights or loading.",
                          "1%% low de %s fps é %s%% da média de %s fps: quedas perceptíveis em lutas ou carregamentos.", nums)
            else:
                _ses_both(out, "ok", "Smooth: 1%% low %s fps is %s%% of the %s fps average.",
                          "Fluido: 1%% low de %s fps é %s%% da média de %s fps.", nums)
        spm = ft.get("stutters_per_min")
        if spm is not None and spm >= 3 and fps["exact"]:
            _ses_both(out, "warn", "%s stutters (frames over 2x the median): %s per minute.",
                      "%s travadas (quadros acima de 2x a mediana): %s por minuto.", [N(ft["stutters"]), N(spm, 1)])
        if flat:
            _ses_both(out, "ok", "FPS held flat at about %s: a frame cap (in-game limit or V-Sync) is in control.",
                      "O FPS ficou travado em cerca de %s: um limite de quadros (do jogo ou V-Sync) está no controle.",
                      [N(fps["avg"])])
        elif gpu["util_avg"] is not None:
            if gpu["util_avg"] < 85:
                _ses_both(out, "warn", "GPU averaged %s%% busy: the CPU (or a frame cap) limits the FPS, not the RTX 4060.",
                          "A GPU ficou em média %s%% ocupada: a CPU (ou um limite de quadros) segura o FPS, não a RTX 4060.",
                          [N(gpu["util_avg"])])
            elif gpu["util_avg"] >= 95:
                _ses_both(out, "ok", "GPU-bound (%s%% average load): the RTX 4060 sets the FPS.",
                          "Limitado pela GPU (%s%% de carga média): a RTX 4060 define o FPS.", [N(gpu["util_avg"])])
    if cpu["temp_max"] is not None:
        share = 100.0 * ta["cpu_90c_s"] / secs
        if cpu["temp_max"] >= 95:
            _ses_both(out, "bad", "CPU reached %s \u00b0C and spent %s s (%s%% of the session) at 90 \u00b0C or more: "
                                  "thermal limit. Clean the fans, use the Performance fan mode or cap the FPS.",
                      "A CPU chegou a %s \u00b0C e passou %s s (%s%% da sessão) a 90 \u00b0C ou mais: limite térmico. "
                      "Limpe as ventoinhas, use o modo de ventoinha Desempenho ou limite o FPS.",
                      [N(cpu["temp_max"]), N(ta["cpu_90c_s"]), N(share)])
        elif cpu["temp_max"] >= 90 or share > 10:
            _ses_both(out, "warn", "CPU peaked at %s \u00b0C (p95 %s \u00b0C), %s s at 90 \u00b0C or more.",
                      "A CPU teve pico de %s \u00b0C (p95 %s \u00b0C), %s s a 90 \u00b0C ou mais.",
                      [N(cpu["temp_max"]), N(cpu["temp_p95"] or cpu["temp_max"]), N(ta["cpu_90c_s"])])
        else:
            _ses_both(out, "ok", "CPU temperature fine: average %s \u00b0C, peak %s \u00b0C.",
                      "Temperatura da CPU ok: média %s \u00b0C, pico %s \u00b0C.", [N(cpu["temp_avg"]), N(cpu["temp_max"])])
    else:
        out.append({"sev": "warn", "en": "No CPU temperature: open HWiNFO with Shared Memory Support on to record it.",
                    "pt": "Sem temperatura da CPU: abra o HWiNFO com Shared Memory Support ligado para gravar."})
    if gpu["temp_max"] is not None:
        if gpu["temp_max"] >= 87:
            _ses_both(out, "bad", "GPU reached %s \u00b0C (%s s at 85 \u00b0C or more): it is clocking down to protect itself.",
                      "A GPU chegou a %s \u00b0C (%s s a 85 \u00b0C ou mais): ela reduz o clock para se proteger.",
                      [N(gpu["temp_max"]), N(ta["gpu_85c_s"])])
        elif gpu["temp_max"] >= 83:
            _ses_both(out, "warn", "GPU peaked at %s \u00b0C (average %s \u00b0C): close to its 87 \u00b0C limit.",
                      "A GPU teve pico de %s \u00b0C (média %s \u00b0C): perto do limite de 87 \u00b0C.",
                      [N(gpu["temp_max"]), N(gpu["temp_avg"])])
        else:
            _ses_both(out, "ok", "GPU temperature fine: average %s \u00b0C, peak %s \u00b0C.",
                      "Temperatura da GPU ok: média %s \u00b0C, pico %s \u00b0C.", [N(gpu["temp_avg"]), N(gpu["temp_max"])])
    if thr["gpu_pct"] is not None and thr["gpu_pct"] >= 5:
        _ses_both(out, "warn", "GPU throttled (thermal / hardware slowdown) during %s%% of the session.",
                  "A GPU reduziu o clock (térmico / hardware) em %s%% da sessão.", [N(thr["gpu_pct"])])
    pc = (thr.get("reasons") or {}).get("sw_power_cap")
    if pc is not None and pc >= 50 and gpu["power_avg"]:
        _ses_both(out, "ok", "GPU at its power limit %s%% of the time (%s W average): normal for a laptop under full load.",
                  "GPU no limite de energia em %s%% do tempo (%s W de média): normal para notebook em carga total.",
                  [N(pc), N(gpu["power_avg"])])
    if thr["cpu_pct"] is not None and thr["cpu_pct"] >= 2:
        _ses_both(out, "warn", "CPU thermal throttling in %s%% of the samples.",
                  "A CPU reduziu o clock por temperatura em %s%% das amostras.", [N(thr["cpu_pct"], 1)])
    if gpu["vram_max"] is not None and gpu["vram_max"] >= 7.4:
        _ses_both(out, "warn", "VRAM peaked at %s GB of 8 GB: lower texture quality if you see hitches.",
                  "A VRAM chegou a %s GB de 8 GB: baixe a qualidade de textura se notar engasgos.", [N(gpu["vram_max"], 1)])
    if st["ram"]["used_max_gb"] is not None and st["ram"]["used_max_gb"] >= 34:
        _ses_both(out, "warn", "RAM peaked at %s GB of 40 GB: close programs in the background.",
                  "A RAM chegou a %s GB de 40 GB: feche programas em segundo plano.", [N(st["ram"]["used_max_gb"], 1)])
    return out


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def _ses_load(sid):
    meta = read_json(_ses_path(sid, ".meta.json"), None)
    samples = read_jsonl(_ses_path(sid, ".jsonl"))
    if not isinstance(meta, dict):
        if not samples:
            raise ApiError(404, L("Session not found.", "Sessão não encontrada."))
        ts = [s.get("ts") for s in samples if _ses_num(s.get("ts"))]
        meta = {"id": sid, "game": samples[-1].get("process"), "label": None, "source": "recovered",
                "start": ts[0] if ts else None, "end": ts[-1] if ts else None,
                "seconds": int(ts[-1] - ts[0]) + 1 if len(ts) > 1 else len(samples), "recovered": True}
    meta.setdefault("id", sid)
    return meta, samples


def _ses_iso(ts):
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _ses_public_meta(meta):
    m = {k: v for k, v in meta.items() if k != "ft_hist"}
    m["start_iso"], m["end_iso"] = _ses_iso(meta.get("start")), _ses_iso(meta.get("end"))
    return m


_SES_SUM_V = "v2"     # bump when the list row gains fields (old .sum.json caches are rebuilt)


def session_oc_info(meta):
    """GPU offset state of a session from its meta: stock / oc / mixed (changed while playing) / unknown."""
    oc = (meta or {}).get("oc")
    if not isinstance(oc, dict) or not isinstance(oc.get("start"), dict):
        return {"state": "unknown", "core_mhz": None, "mem_mhz": None}
    st = oc["start"]
    en = oc.get("end") if isinstance(oc.get("end"), dict) else st
    try:
        c, m = int(st.get("core_mhz") or 0), int(st.get("mem_mhz") or 0)
        ce, me = int(en.get("core_mhz") or 0), int(en.get("mem_mhz") or 0)
    except (TypeError, ValueError):
        return {"state": "unknown", "core_mhz": None, "mem_mhz": None}
    if oc.get("changed") or (c, m) != (ce, me):
        state = "mixed"
    else:
        state = "stock" if (c, m) == (0, 0) else "oc"
    return {"state": state, "core_mhz": c, "mem_mhz": m, "end_core_mhz": ce, "end_mem_mhz": me, "src": oc.get("src")}


def session_oc_now():
    """Offsets right now, for the VOLT-side recorder (in-process: the OC module's own reading)."""
    try:
        if "oc_dev" in globals():
            c, m = oc_dev().get_offsets()
            return {"core_mhz": int(c), "mem_mhz": int(m)}, ("sim" if getattr(oc_dev(), "sim", False) else "nvml")
    except Exception:
        pass
    return None, None


def _ses_summary(sid):
    """List row, cached in <id>.sum.json while the session files are unchanged."""
    key = [_SES_SUM_V]
    for ext in (".jsonl", ".meta.json"):
        try:
            stt = os.stat(_ses_path(sid, ext))
            key.append([stt.st_size, int(stt.st_mtime)])
        except OSError:
            key.append(None)
    cache = read_json(_ses_path(sid, ".sum.json"), None)
    if isinstance(cache, dict) and cache.get("key") == key and isinstance(cache.get("row"), dict):
        return cache["row"]
    meta, samples = _ses_load(sid)
    st = session_stats(meta, samples)
    tp = [v for v in (st["throttle"]["gpu_pct"], st["throttle"]["cpu_pct"]) if v is not None]
    row = {"id": sid, "start": _ses_iso(meta.get("start")), "end": _ses_iso(meta.get("end")), "seconds": st["seconds"],
           "game": meta.get("game"), "label": meta.get("label"), "avg_fps": st["fps"]["avg"], "p1_low": st["fps"]["p1"],
           "cpu_temp_max": st["cpu"]["temp_max"], "gpu_temp_max": st["gpu"]["temp_max"],
           "throttle_pct": max(tp) if tp else None, "active": bool(meta.get("active")), "source": meta.get("source"),
           "ts": meta.get("start"), "oc": session_oc_info(meta),
           "gpu_temp_avg": st["gpu"]["temp_avg"], "gpu_power_avg": st["gpu"]["power_avg"],
           "gpu_util_avg": st["gpu"]["util_avg"], "gpu_clock_avg": st["gpu"]["clock_avg"],
           "gpu_bound_pct": st["gpu"]["bound_pct"], "power_cap_pct": st["throttle"]["power_pct"],
           "thermal_pct": st["throttle"]["thermal_pct"]}
    if not meta.get("active"):
        try:
            write_json(_ses_path(sid, ".sum.json"), {"key": key, "row": row})
        except OSError:
            pass
    return row


def sessions_list():
    _ses_demo_seed()
    try:
        names = os.listdir(SESSIONS_DIR)
    except OSError:
        return []
    ids = sorted({n[:-6] for n in names if n.endswith(".jsonl")} | {n[:-10] for n in names if n.endswith(".meta.json")})
    rows = []
    for sid in ids:
        if not _SES_ID_RX.match(sid):
            continue
        try:
            rows.append(_ses_summary(sid))
        except ApiError:
            continue
        except Exception:
            log_exc("sessions: summary of %s" % sid)
    rows.sort(key=lambda r: -(safe_float(r.get("ts"), 0) or 0))
    return rows


def session_detail(sid):
    _ses_demo_seed()
    meta, samples = _ses_load(sid)
    st = session_stats(meta, samples)
    return {"meta": _ses_public_meta(meta), "stats": st, "series": session_series(meta, samples),
            "findings": session_findings(st, meta)}


def _ses_recording_ids():
    ids = set()
    rec = _SES["rec"]
    if rec is not None:
        ids.add(rec["id"])
    try:
        live = overlay_status().get("session") if "overlay_status" in globals() else None
        if live and live.get("id"):
            ids.add(live["id"])
    except Exception:
        pass
    return ids


def session_delete(sid):
    _ses_path(sid, ".jsonl")   # validates the id
    if sid in _ses_recording_ids():
        raise ApiError(409, L("This session is still recording. Stop it first.", "Esta sessão ainda está gravando. Pare antes."))
    found = False
    for ext in (".jsonl", ".meta.json", ".sum.json"):
        p = _ses_path(sid, ext)
        if os.path.exists(p):
            os.remove(p)
            found = found or ext != ".sum.json"
    if not found:
        raise ApiError(404, L("Session not found.", "Sessão não encontrada."))
    log("session deleted: %s" % sid)
    return {"ok": True, "id": sid}


_SES_CMP_KEYS = (
    ("avg_fps", "fps", "avg", "up"), ("p1_low", "fps", "p1", "up"), ("p01_low", "fps", "p01", "up"),
    ("ft_p99", "frametime", "p99", "down"), ("stutters_per_min", "frametime", "stutters_per_min", "down"),
    ("cpu_temp_avg", "cpu", "temp_avg", "down"), ("cpu_temp_max", "cpu", "temp_max", "down"),
    ("gpu_temp_avg", "gpu", "temp_avg", "down"), ("gpu_temp_max", "gpu", "temp_max", "down"),
    ("gpu_power_avg", "gpu", "power_avg", None), ("gpu_util_avg", "gpu", "util_avg", None),
    ("cpu_util_avg", "cpu", "util_avg", None), ("gpu_throttle_pct", "throttle", "gpu_pct", "down"),
    ("cpu_throttle_pct", "throttle", "cpu_pct", "down"), ("cpu_90c_s", "time_above", "cpu_90c_s", "down"))


def session_compare(a, b):
    da, db = session_detail(a), session_detail(b)
    sa, sb = da["stats"], db["stats"]
    delta = {}
    for name, g, k, better in _SES_CMP_KEYS:
        va, vb = sa[g].get(k), sb[g].get(k)
        d = {"a": va, "b": vb, "diff": None, "pct": None, "better": better, "winner": None}
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            d["diff"] = round(vb - va, 2)
            d["pct"] = round(100.0 * (vb - va) / va, 1) if va else None
            if better and vb != va:
                d["winner"] = "b" if ((vb > va) == (better == "up")) else "a"
        delta[name] = d
    findings = []
    na = da["meta"].get("label") or da["meta"].get("game") or a
    nb = db["meta"].get("label") or db["meta"].get("game") or b
    f = delta["avg_fps"]
    if f["pct"] is not None:
        p = _ses_n(f["pct"], 1)
        sign = "+" if f["pct"] >= 0 else ""
        findings.append({"sev": "ok" if f["pct"] > -3 else "warn",
                         "en": "B (%s) averages %s%s%% FPS vs A (%s): %.0f vs %.0f." % (nb, sign, p[0], na, f["b"], f["a"]),
                         "pt": "B (%s) tem %s%s%% de FPS médio contra A (%s): %.0f contra %.0f." % (nb, sign, p[1], na, f["b"], f["a"])})
    f = delta["p1_low"]
    if f["pct"] is not None:
        p = _ses_n(f["pct"], 1)
        sign = "+" if f["pct"] >= 0 else ""
        findings.append({"sev": "ok" if f["pct"] >= -3 else "warn",
                         "en": "1%% low: %.0f -> %.0f fps (%s%s%%)." % (f["a"], f["b"], sign, p[0]),
                         "pt": "1%% low: %.0f -> %.0f fps (%s%s%%)." % (f["a"], f["b"], sign, p[1])})
    for name, en, pt in (("cpu_temp_max", "CPU peak", "Pico da CPU"), ("gpu_temp_max", "GPU peak", "Pico da GPU")):
        f = delta[name]
        if f["diff"] is not None and abs(f["diff"]) >= 2:
            findings.append({"sev": "ok" if f["diff"] < 0 else "warn",
                             "en": "%s: %.0f -> %.0f \u00b0C (%+.0f \u00b0C)." % (en, f["a"], f["b"], f["diff"]),
                             "pt": "%s: %.0f -> %.0f \u00b0C (%+.0f \u00b0C)." % (pt, f["a"], f["b"], f["diff"])})
    oa, ob = session_oc_info(da["meta"]), session_oc_info(db["meta"])

    def octxt(o, pt=False):
        if o["state"] == "stock":
            return "original" if pt else "stock"
        if o["state"] == "oc":
            return "OC %+d/%+d MHz" % (o["core_mhz"], o["mem_mhz"])
        return ("mudou durante a sessão" if pt else "changed mid-session") if o["state"] == "mixed" else \
            ("desconhecido" if pt else "unknown")
    if oa["state"] != ob["state"] or (oa.get("core_mhz"), oa.get("mem_mhz")) != (ob.get("core_mhz"), ob.get("mem_mhz")):
        findings.append({"sev": "ok", "en": "GPU offsets: A %s, B %s." % (octxt(oa), octxt(ob)),
                         "pt": "Offsets da GPU: A %s, B %s." % (octxt(oa, True), octxt(ob, True))})
    if (da["meta"].get("game") or "").lower() != (db["meta"].get("game") or "").lower():
        findings.append({"sev": "warn", "en": "Different games: compare the FPS with care.",
                         "pt": "Jogos diferentes: compare o FPS com cuidado."})

    def mini(d):
        s = d["series"]
        return {"meta": d["meta"], "stats": d["stats"], "findings": d["findings"],
                "series": {"t": s["t"], "fps": s.get("fps"), "cpu_temp": s.get("cpu_temp"), "gpu_temp": s.get("gpu_temp")}}
    return {"a": mini(da), "b": mini(db), "delta": delta, "findings": findings, "oc": {"a": oa, "b": ob}}


# ---------------------------------------------------------------------------
# Measured OC gain: same game, sessions with an offset vs stock sessions (both known, unchanged while playing)
# ---------------------------------------------------------------------------

SES_OC_MIN_S = 120
SES_OC_NOISE_PCT = 2.0     # FPS differences smaller than this between different matches are noise


def _ses_wmean(rows, k):
    num = den = 0.0
    for r in rows:
        v = r.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            w = float(r.get("seconds") or 0)
            num += v * w
            den += w
    return round(num / den, 1) if den else None


def _ses_group(rows):
    return {"n": len(rows), "minutes": int(round(sum(float(r.get("seconds") or 0) for r in rows) / 60.0)),
            "avg_fps": _ses_wmean(rows, "avg_fps"), "p1_low": _ses_wmean(rows, "p1_low"),
            "gpu_temp_avg": _ses_wmean(rows, "gpu_temp_avg"), "gpu_temp_max": _ses_wmean(rows, "gpu_temp_max"),
            "gpu_power_avg": _ses_wmean(rows, "gpu_power_avg"), "ids": [r["id"] for r in rows]}


def sessions_oc_measured(rows=None):
    """Per game: the most-played offset setting against stock. Deltas are measured (different matches, so FPS
    differences under SES_OC_NOISE_PCT are called noise)."""
    rows = sessions_list() if rows is None else rows
    use = [r for r in rows if not r.get("active") and (r.get("seconds") or 0) >= SES_OC_MIN_S and r.get("avg_fps")
           and (r.get("oc") or {}).get("state") in ("stock", "oc")]
    games = collections.OrderedDict()
    for r in use:
        games.setdefault((r.get("game") or "?").lower(), []).append(r)
    out, pending = [], []
    for g, grs in games.items():
        stock = [r for r in grs if r["oc"]["state"] == "stock"]
        sets = collections.Counter()
        for r in grs:
            if r["oc"]["state"] == "oc":
                sets[(r["oc"]["core_mhz"], r["oc"]["mem_mhz"])] += float(r.get("seconds") or 0)
        if not stock or not sets:
            pending.append({"game": grs[0].get("game"), "has": "stock" if stock else "oc", "n": len(grs)})
            continue
        (core, mem), _w = sets.most_common(1)[0]
        withoc = [r for r in grs if r["oc"]["state"] == "oc" and (r["oc"]["core_mhz"], r["oc"]["mem_mhz"]) == (core, mem)]
        a, b = _ses_group(stock), _ses_group(withoc)

        def pct(k):
            return round(100.0 * (b[k] - a[k]) / a[k], 1) if a.get(k) and b.get(k) is not None else None

        def diff(k):
            return round(b[k] - a[k], 1) if a.get(k) is not None and b.get(k) is not None else None
        d = {"avg_fps_pct": pct("avg_fps"), "p1_low_pct": pct("p1_low"), "gpu_temp_avg": diff("gpu_temp_avg"),
             "gpu_temp_max": diff("gpu_temp_max"), "gpu_power_avg": diff("gpu_power_avg")}
        f = d["avg_fps_pct"]
        verdict = "noise" if f is None or abs(f) < SES_OC_NOISE_PCT else ("gain" if f > 0 else "loss")
        out.append({"game": grs[0].get("game"), "oc": {"core_mhz": core, "mem_mhz": mem}, "stock": a, "with": b,
                    "delta": d, "verdict": verdict, "noise_pct": SES_OC_NOISE_PCT,
                    "pair": [stock[0]["id"], withoc[0]["id"]]})
    out.sort(key=lambda x: -min(x["stock"]["minutes"], x["with"]["minutes"]))
    return {"games": out, "best": out[0] if out else None, "pending": pending, "min_s": SES_OC_MIN_S}


# ---------------------------------------------------------------------------
# VOLT-side recorder (used when the overlay runtime is not running: demo, or sensors only on Windows)
# ---------------------------------------------------------------------------

def _ses_rec_meta(rec, active):
    now = time.time()
    meta = {"id": rec["id"], "version": 1, "game": rec["game"], "label": rec["label"], "process": rec["game"],
            "source": "volt", "start": rec["start"], "end": round(now, 3), "seconds": int(round(now - rec["start"])),
            "samples": rec["samples"], "active": active, "last_frame_ts": None}
    cur, src = session_oc_now()
    if cur is not None:
        rec.setdefault("oc_start", cur)
        if cur != rec["oc_start"]:
            rec["oc_changed"] = True
        meta["oc"] = {"start": rec["oc_start"], "end": cur, "changed": bool(rec.get("oc_changed")), "src": src}
    if rec["n"]:
        meta.update({"frames": int(rec["n"]), "ft_sum_ms": round(rec["ft_sum"], 3), "ft_max": round(rec["ft_max"], 3),
                     "ft_bin_ms": 0.1, "ft_hist": {k: int(round(v)) for k, v in rec["hist"].items() if round(v)}})
    write_json(_ses_path(rec["id"], ".meta.json"), meta)


def _ses_rec_loop(rec):
    path = _ses_path(rec["id"], ".jsonl")
    rnd = random.Random(7)
    while not rec["stop"].wait(1.0):
        try:
            s = overlay_sample()
            fps = _ses_num(s.get("fps"))
            frames = int(round(fps)) if fps else 0
            low = _ses_num(s.get("fps_1low"))
            row = {"ts": round(time.time(), 3), "fps": _ses_r(fps), "fps_1low_window": _ses_r(low),
                   "ft_p99": _ses_r(1000.0 / low, 3) if low else None, "frames": frames, "process": s.get("process")}
            for k in ("gpu_util", "gpu_temp", "gpu_clock", "gpu_mem_clock", "gpu_power", "vram", "gpu_reasons", "cpu_util",
                      "cpu_temp", "cpu_clock", "cpu_power", "cpu_thr", "ram", "latency", "battery"):
                row[k] = s.get(k)
            append_jsonl(path, row)
            if fps:   # only demo has fps here: spread the second's frames around its mean (histogram for the lows)
                for _ in range(20):
                    v = 1000.0 / fps * max(0.2, 1.0 + rnd.gauss(0, 0.07)) * (2.7 if rnd.random() < 0.01 else 1.0)
                    rec["hist"][str(min(2500, int(v * 10)))] += frames / 20.0
                    rec["ft_max"] = max(rec["ft_max"], v)
                rec["n"] += frames
                rec["ft_sum"] += 1000.0
            rec["samples"] += 1
            if rec["samples"] % 10 == 0:
                _ses_rec_meta(rec, active=True)
        except Exception:
            log_exc("sessions: recorder")
    _ses_rec_meta(rec, active=False)


def sessions_start(label=None):
    label = (str(label).strip()[:80] or None) if label else None
    if "overlay_send_cmd" in globals() and overlay_send_cmd("session_start", label=label):
        return {"ok": True, "via": "overlay", "id": None, "label": label,
                "message": L("Recording in the overlay: it follows the game in focus.",
                             "Gravando pelo overlay: ele acompanha o jogo em foco.")}
    with _SES_LOCK:
        if _SES["rec"] is not None:
            raise ApiError(409, L("A session is already recording.", "Já existe uma sessão gravando."))
        s = overlay_sample() if "overlay_sample" in globals() else {}
        game = s.get("process") or "manual"
        sid = "s%s_%s" % (ts_compact(), re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(game)[0])[:32] or "manual")
        os.makedirs(SESSIONS_DIR, exist_ok=True)
        rec = {"id": sid, "game": game, "label": label, "start": round(time.time(), 3), "samples": 0,
               "stop": threading.Event(), "hist": collections.Counter(), "n": 0, "ft_sum": 0.0, "ft_max": 0.0}
        _ses_rec_meta(rec, active=True)
        rec["thread"] = threading.Thread(target=_ses_rec_loop, args=(rec,), name="volt-session", daemon=True)
        _SES["rec"] = rec
        rec["thread"].start()
    emit("session", {"state": "recording", "id": sid})
    msg = None if (DEMO or s.get("fps")) else L("The overlay is not running: this session records sensors only (no FPS).",
                                                "O overlay não está rodando: esta sessão grava só sensores (sem FPS).")
    return {"ok": True, "via": "volt", "id": sid, "label": label, "message": msg}


def sessions_stop():
    stopped = []
    with _SES_LOCK:
        rec, _SES["rec"] = _SES["rec"], None
    if rec is not None:
        rec["stop"].set()
        rec["thread"].join(5)
        stopped.append(rec["id"])
    if "overlay_send_cmd" in globals() and overlay_send_cmd("session_stop"):
        stopped.append("overlay")
    if stopped:
        emit("session", {"state": "stopped", "ids": stopped})
    return {"ok": True, "stopped": stopped}


def sessions_shutdown():
    """Close a VOLT-side recording cleanly (lead: add to SRV_SHUTDOWN_NAMES). The overlay's own session goes on."""
    if _SES["rec"] is not None:
        with _SES_LOCK:
            rec, _SES["rec"] = _SES["rec"], None
        if rec is not None:
            rec["stop"].set()
            rec["thread"].join(5)


# ---------------------------------------------------------------------------
# Demo sessions (deterministic: same seed, same numbers)
# ---------------------------------------------------------------------------

_SES_DEMO = (
    # id, game, label, start (local), minutes, fps, low_ratio, gpu_util, cpu_temp, gpu_temp, seed[, (core, mem) offsets]
    ("s20261218_211407_deadlock", "deadlock.exe", "Deadlock ranked", "2026-12-18 21:14:07", 42, 281.0, 0.53, 97, 87.5, 74.5, 11),
    ("s20261220_214522_deadlock", "deadlock.exe", "Deadlock ranked · OC", "2026-12-20 21:45:22", 38, 289.4, 0.53, 97, 87.5,
     75.5, 11, (105, 300)),
    ("s20261219_200215_cs2", "cs2.exe", "CS2 FACEIT", "2026-12-19 20:02:15", 26, 334.0, 0.41, 79, 89.0, 69.0, 23),
    ("s20261220_183044_RocketLeague", "rocketleague.exe", None, "2026-12-20 18:30:44", 14, 199.6, 0.86, 46, 74.0, 63.0, 37),
)


_SES_DEMO_V = 2     # bump to regenerate the demo sessions


def _ses_demo_build(sid, game, label, start, minutes, fps0, low_ratio, gutil, cpu_t, gpu_t, seed, oc=(0, 0)):
    rnd = random.Random(seed)
    t0 = time.mktime(time.strptime(start, "%Y-%m-%d %H:%M:%S"))
    n_s = minutes * 60
    capped = fps0 < 205
    rows, hist = [], collections.Counter()
    n = 0
    ft_sum = ft_max = 0.0
    for i in range(n_s):
        warm = min(1.0, i / 240.0)   # the laptop heats up over the first minutes
        phase = math.sin(i / 47.0) + 0.5 * math.sin(i / 13.0)
        if capped:
            fps = clamp(fps0 + rnd.gauss(0, 0.25), 197.5, 200.2)
        else:
            fps = fps0 * (1.0 + 0.07 * phase + rnd.gauss(0, 0.025))
            if rnd.random() < 0.04:
                fps *= rnd.uniform(0.78, 0.9)     # fights
        frames = int(round(fps))
        mean_ft = 1000.0 / fps
        for _ in range(12):
            v = mean_ft * max(0.3, 1.0 + rnd.gauss(0, 0.045 if capped else 0.09))
            hist[str(min(2500, int(v * 10)))] += frames / 12.0
            ft_sum += v * frames / 12.0
            ft_max = max(ft_max, v)
        # the slow tail that makes the 1% low (CS2: worse pacing)
        tail = 0.0 if capped else frames * (0.018 if low_ratio < 0.45 else 0.012)
        k = 0
        while k < tail:
            v = mean_ft * (rnd.uniform(1.7, 2.6) if low_ratio < 0.45 else rnd.uniform(1.65, 1.98))
            hist[str(min(2500, int(v * 10)))] += 1
            ft_sum += v
            ft_max = max(ft_max, v)
            k += 1
        if not capped and rnd.random() < (0.12 if low_ratio < 0.45 else 0.03):
            v = mean_ft * rnd.uniform(3.0, 6.0)   # real hitches
            hist[str(min(2500, int(v * 10)))] += 1
            ft_sum += v
            ft_max = max(ft_max, v)
        n += frames + int(math.ceil(tail))
        ct = 64 + (cpu_t - 64) * warm + 3.0 * phase + rnd.gauss(0, 1.3)
        if game == "cs2.exe" and rnd.random() < 0.05:
            ct += rnd.uniform(4, 7)               # CS2 hammers the CPU: short 93-96 C spikes
        gt = 52 + (gpu_t - 52) * warm + 1.6 * phase + rnd.gauss(0, 0.6)
        low = fps * clamp(low_ratio + rnd.gauss(0, 0.04), 0.3, 0.99)
        rows.append({"ts": round(t0 + i, 3), "fps": round(fps, 1), "fps_1low_window": round(low, 1),
                     "ft_p99": round(1000.0 / low, 3), "frames": frames, "process": game,
                     "gpu_util": int(clamp(gutil + rnd.gauss(0, 2.0), 20, 99)), "gpu_temp": int(round(gt)),
                     "gpu_clock": int(round((2460 if gutil > 90 else 2310) + 0.4 * oc[0] + 30 * phase + rnd.gauss(0, 12))),
                     "gpu_mem_clock": 8001 + oc[1],
                     "gpu_power": round((78.0 if gutil > 90 else 32 + gutil * 0.5) + (0.6 if oc[0] else 0.0) +
                                        rnd.gauss(0, 1.0), 1),
                     "vram": round((6.2 if game == "deadlock.exe" else 3.9 if game == "cs2.exe" else 2.6) + 0.15 * abs(phase), 2),
                     "gpu_reasons": (0x4 if rnd.random() < 0.78 else 0) if gutil > 90 else (0x1 if rnd.random() < 0.3 else 0),
                     "cpu_util": round(clamp((38 if game == "deadlock.exe" else 55 if game == "cs2.exe" else 22) +
                                             6 * phase + rnd.gauss(0, 3), 5, 95), 1),
                     "cpu_temp": round(ct, 1), "cpu_clock": int(round(4350 - (250 if ct > 92 else 0) + rnd.gauss(0, 60))),
                     "cpu_power": round(42 + 8 * phase + rnd.gauss(0, 2), 1), "cpu_thr": 1 if ct >= 95.5 else 0,
                     "ram": round(21.4 + 1.4 * warm + 0.3 * abs(phase), 1),
                     "latency": round((11.5 if gutil > 90 else 8.0) + rnd.gauss(0, 0.6), 1), "battery": 100})
    meta = {"id": sid, "version": 1, "game": game, "label": label, "process": game, "source": "overlay", "demo": True,
            "start": t0, "end": t0 + n_s, "seconds": n_s, "samples": n_s, "active": False, "last_frame_ts": t0 + n_s - 1,
            "frames": n, "ft_sum_ms": round(ft_sum, 3), "ft_max": round(ft_max, 3), "ft_bin_ms": 0.1,
            "ft_hist": {k: int(round(v)) for k, v in hist.items() if round(v)},
            "demo_v": _SES_DEMO_V,
            "oc": {"start": {"core_mhz": oc[0], "mem_mhz": oc[1]}, "end": {"core_mhz": oc[0], "mem_mhz": oc[1]},
                   "changed": False, "src": "demo"}}
    return meta, rows


def _ses_demo_seed():
    if not DEMO or _SES["seeded"]:
        return
    with _SES_LOCK:
        if _SES["seeded"]:
            return
        os.makedirs(SESSIONS_DIR, exist_ok=True)
        for spec in _SES_DEMO:
            sid = spec[0]
            old = read_json(_ses_path(sid, ".meta.json"), None)
            if isinstance(old, dict) and old.get("demo_v") == _SES_DEMO_V:
                continue
            try:
                os.remove(_ses_path(sid, ".sum.json"))
            except OSError:
                pass
            meta, rows = _ses_demo_build(*spec)
            with open(_ses_path(sid, ".jsonl"), "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, separators=(",", ":")) + "\n")
            write_json(_ses_path(sid, ".meta.json"), meta, indent=None)
        _SES["seeded"] = True


# ---------------------------------------------------------------------------
# Routes (compare is registered before <id> so "compare" is never read as an id)
# ---------------------------------------------------------------------------

@route("GET", "/api/sessions")
def api_sessions_list(req):
    return sessions_list()


@route("GET", "/api/sessions/compare")
def api_sessions_compare(req):
    a, b = req.query.get("a"), req.query.get("b")
    if not a or not b:
        raise ApiError(400, L("Choose two sessions to compare.", "Escolha duas sessões para comparar."))
    return session_compare(a, b)


@route("POST", "/api/sessions/start")
def api_sessions_start(req):
    body = req.body if isinstance(req.body, dict) else {}
    return sessions_start(body.get("label"))


@route("POST", "/api/sessions/stop")
def api_sessions_stop(req):
    return sessions_stop()


@route("POST", "/api/sessions/delete")
def api_sessions_delete(req):
    body = req.body if isinstance(req.body, dict) else {}
    return session_delete(body.get("id"))


@route("GET", "/api/sessions/<id>")
def api_sessions_detail(req):
    return session_detail(req.params.get("id"))
