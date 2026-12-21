# ===========================================================================
# MODULE 47_net.py
# ===========================================================================
# -*- coding: utf-8 -*-
# 47_net.py  |  network lab (port of reports/S5_netlab/voltnet.py): gateway + Valve SDR relays (Sao Paulo "gru" vs
# Santiago/Buenos Aires/Lima), ICMP timed with perf_counter, loss with a Wilson interval, bufferbloat under load
# (Cloudflare __down/__up) with an A to F grade, CS2 max matchmaking ping suggestion.
#
# Public: net_test(job, appid=730, bufferbloat=True, count=50, hz=10), net_last(), net_history(limit),
#         net_summarize(samples), net_wilson(lost, n), net_grade(added_ms), net_sdr_config(appid), net_pick_pops(sdr),
#         net_maxping_suggestion(best_home, neighbors)
# Routes: POST /api/net/test -> job ; GET /api/net/last

NET_LAST_FILE = os.path.join(PATHS["runs"], "net_last.json")
NET_HISTORY_FILE = os.path.join(PATHS["runs"], "net_history.jsonl")
NET_SDR_URL = "https://api.steampowered.com/ISteamApps/GetSDRConfig/v1/?appid=%d"
NET_CF_DOWN = "https://speed.cloudflare.com/__down?bytes=%d"
NET_CF_UP = "https://speed.cloudflare.com/__up"
NET_APPS = {730: "Counter-Strike 2", 1422450: "Deadlock"}
NET_POP_CODES = ("gru", "scl", "eze", "lim")
NET_POP_NAMES = {"gru": L("São Paulo", "São Paulo"), "scl": L("Santiago (Chile)", "Santiago (Chile)"),
                 "eze": L("Buenos Aires (Argentina)", "Buenos Aires (Argentina)"), "lim": L("Lima (Peru)", "Lima (Peru)")}
NET_WAVEFORM_GRADES = ((5, "A+"), (30, "A"), (60, "B"), (200, "C"), (400, "D"))
# Demo only: documentation-range addresses (RFC 5737), never pinged for real.
NET_DEMO_SDR = {"revision": 0, "pops": {
    "gru": {"desc": "Sao Paulo (Brazil)", "relays": [{"ipv4": "203.0.113.10"}, {"ipv4": "203.0.113.11"}]},
    "scl": {"desc": "Santiago (Chile)", "relays": [{"ipv4": "203.0.113.20"}]},
    "eze": {"desc": "Buenos Aires (Argentina)", "relays": [{"ipv4": "203.0.113.30"}]},
    "lim": {"desc": "Lima (Peru)", "relays": [{"ipv4": "203.0.113.40"}]}}}
NET_DEMO_RTT = {"gateway": (0.6, 0.15), "gru": (4.1, 0.5), "eze": (34.0, 1.2), "scl": (52.0, 1.5), "lim": (68.0, 2.0),
                "1.1.1.1": (3.2, 0.4)}


# ---------------------------------------------------------------------------
# ICMP via IcmpSendEcho (no admin needed). The reply's RoundTripTime is whole milliseconds, so the call is timed
# with perf_counter (QPC) instead.
# ---------------------------------------------------------------------------

class NetIcmp(object):
    """One instance per thread (Windows). send() -> (rtt_ms or None, status, reply_ip)."""

    def __init__(self, payload_size=32):
        if not IS_WIN:
            raise OSError("IcmpSendEcho is Windows-only")
        self.iph = ctypes.WinDLL("iphlpapi", use_last_error=True)
        self.iph.IcmpCreateFile.restype = ctypes.c_void_p
        self.iph.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint16,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
        self.iph.IcmpSendEcho.restype = ctypes.c_uint32
        self.iph.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
        self.h = self.iph.IcmpCreateFile()
        if not self.h or self.h == ctypes.c_void_p(-1).value:
            raise OSError("IcmpCreateFile failed")
        self.payload = ctypes.create_string_buffer(os.urandom(payload_size), payload_size)
        self.size = payload_size
        self.reply = ctypes.create_string_buffer(64 + payload_size + 8)

    def send(self, ip, timeout_ms=1000, ttl=None):
        addr = struct.unpack("<I", socket.inet_aton(ip))[0]
        opts = None
        if ttl:
            # IP_OPTION_INFORMATION: Ttl, Tos, Flags, OptionsSize, then the OptionsData pointer (offset 8 on x64,
            # 16 bytes total; offset 4 on 32-bit). Zero-filled 16 bytes is valid for both layouts.
            opts = ctypes.create_string_buffer(struct.pack("<BBBB4xQ", int(ttl), 0, 0, 0, 0), 16)
        t0 = time.perf_counter()
        n = self.iph.IcmpSendEcho(self.h, addr, self.payload, self.size, opts, self.reply, len(self.reply), int(timeout_ms))
        dt = (time.perf_counter() - t0) * 1000.0
        if n == 0:
            return None, ctypes.get_last_error() or 11010, None
        raddr, status, _rtt_int = struct.unpack_from("<III", self.reply.raw, 0)
        rip = socket.inet_ntoa(struct.pack("<I", raddr))
        return (dt if status in (0, 11013) else None), status, rip

    def close(self):
        if self.h:
            self.iph.IcmpCloseHandle(self.h)
            self.h = None


# ---------------------------------------------------------------------------
# Statistics: nearest-rank percentiles, jitter (3 definitions), spikes, loss + Wilson CI + bursts
# ---------------------------------------------------------------------------

def net_pct(sorted_vals, p):
    if not sorted_vals:
        return None
    k = max(0, min(len(sorted_vals) - 1, int(math.ceil(p / 100.0 * len(sorted_vals))) - 1))
    return sorted_vals[k]


def net_wilson(lost, n, z=1.96):
    if n == 0:
        return (0.0, 100.0)
    p = lost / float(n)
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4.0 * n * n)) / den
    return (round(100 * max(0.0, c - h), 2), round(100 * min(1.0, c + h), 2))


def net_summarize(samples):
    """samples: rtt_ms or None (lost), in send order."""
    n = len(samples)
    got = [x for x in samples if x is not None]
    lost = n - len(got)
    res = {"n": n, "lost": lost, "loss_pct": round(100.0 * lost / n, 2) if n else None, "loss_ci95": list(net_wilson(lost, n))}
    bursts, run = [], 0
    for x in samples:
        if x is None:
            run += 1
        elif run:
            bursts.append(run)
            run = 0
    if run:
        bursts.append(run)
    res["loss_bursts"] = {"count": len(bursts), "max": max(bursts) if bursts else 0}
    if not got:
        return res
    s = sorted(got)
    p50 = net_pct(s, 50)
    mad = net_pct(sorted(abs(x - p50) for x in got), 50)
    diffs = [abs(b - a) for a, b in zip(got, got[1:])]
    j3550 = 0.0
    for d in diffs:
        j3550 += (d - j3550) / 16.0
    spike_thr = p50 + max(10.0, 3 * mad)
    res.update({
        "min": round(s[0], 3), "p50": round(p50, 3), "p95": round(net_pct(s, 95), 3), "p99": round(net_pct(s, 99), 3),
        "max": round(s[-1], 3), "mean": round(sum(got) / len(got), 3),
        "jitter_ms": round(sum(diffs) / len(diffs), 3) if diffs else 0.0,
        "jitter_rfc3550_ms": round(j3550, 3),
        "pdv_p99_minus_min_ms": round(net_pct(s, 99) - s[0], 3),
        "spikes": sum(1 for x in got if x > spike_thr), "spike_threshold_ms": round(spike_thr, 3),
    })
    return res


def net_grade(added_ms):
    for limit, g in NET_WAVEFORM_GRADES:
        if added_ms < limit:
            return g
    return "F"


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------

def _net_simulated(key):
    mu, sd = NET_DEMO_RTT.get(key, (20.0, 1.0))
    rng = random.Random(sum(ord(ch) for ch in key))

    def fn():
        v = mu + abs(rng.gauss(0, sd))
        if rng.random() < 0.01:
            v += rng.uniform(8, 20)
        return round(v, 3)
    return fn


def _net_probe_fn(ip, timeout_ms=1000, sim_key=None):
    """Returns (callable -> rtt or None, closer)."""
    if DEMO or not IS_WIN:
        return _net_simulated(sim_key or ip), (lambda: None)
    icmp = NetIcmp()
    return (lambda: icmp.send(ip, timeout_ms)[0]), icmp.close


def net_probe_loop(probe_fn, hz, seconds, out_list, stop=None, job=None):
    """Paced sampling with absolute deadlines (no drift)."""
    period = 1.0 / hz
    t_next = time.perf_counter()
    end = t_next + seconds
    while time.perf_counter() < end and not (stop and stop.is_set()) and not job_cancelled(job):
        try:
            out_list.append(probe_fn())
        except Exception:
            out_list.append(None)
        t_next += period
        delay = t_next - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        else:
            t_next = time.perf_counter()


def _net_ping(ip, count=50, hz=10, timeout_ms=1000, sim_key=None, job=None):
    fn, close = _net_probe_fn(ip, timeout_ms, sim_key)
    out = []
    try:
        if DEMO or not IS_WIN:
            out = [fn() for _ in range(count)]
        else:
            net_probe_loop(fn, hz, count / float(hz), out, job=job)
    finally:
        close()
    return out


# ---------------------------------------------------------------------------
# Valve SDR relays
# ---------------------------------------------------------------------------

def net_sdr_config(appid=730, max_age_s=86400, timeout=10):
    """-> (config dict or None, source: live | cache | stale_cache | demo | None)."""
    appid = int(appid)
    cache = os.path.join(PATHS["cache"], "sdr_%d.json" % appid)
    if DEMO:
        return copy.deepcopy(NET_DEMO_SDR), "demo"
    try:
        if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < max_age_s:
            data = read_json(cache, None)
            if isinstance(data, dict) and data.get("pops"):
                return data, "cache"
    except OSError:
        pass
    try:
        import ssl
        req = urllib.request.Request(NET_SDR_URL % appid, headers={"User-Agent": "VOLT/%s" % APP_VERSION})
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
            data = json.loads(r.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("pops"):
            write_json(cache, data, indent=None)
            return data, "live"
    except Exception as e:
        log("net: SDR config download failed: %s" % e, level="warn")
    data = read_json(cache, None)
    if isinstance(data, dict) and data.get("pops"):
        return data, "stale_cache"
    if not IS_WIN:
        return copy.deepcopy(NET_DEMO_SDR), "demo"
    return None, None


def net_pick_pops(sdr, codes=NET_POP_CODES, max_relays=4):
    """South America POPs by CODE (never by the geo field order). -> {code: {desc, relays:[ip], home}}"""
    out = {}
    for code, pop in ((sdr or {}).get("pops") or {}).items():
        if code not in codes:
            continue
        ips = [r.get("ipv4") for r in (pop.get("relays") or []) if isinstance(r, dict) and r.get("ipv4")]
        ips = [ip for ip in ips if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", str(ip))]
        if ips:
            out[code] = {"desc": pop.get("desc") or code, "relays": ips[:max_relays], "home": code == "gru"}
    return out


def _net_pop_measure(code, pop, count, hz, job):
    """Quick 5-ping screen of each relay, then `count` pings to the best responder."""
    best_ip, best_p50 = None, None
    for ip in pop["relays"]:
        if job_cancelled(job):
            break
        s = net_summarize(_net_ping(ip, count=5, hz=hz, timeout_ms=800, sim_key=code, job=job))
        if s.get("p50") is not None and (best_p50 is None or s["p50"] < best_p50):
            best_ip, best_p50 = ip, s["p50"]
    if not best_ip:
        return {"code": code, "name": NET_POP_NAMES.get(code, L(code)), "desc": pop["desc"], "home": pop["home"],
                "relay": None, "stats": None, "answered": False}
    st = net_summarize(_net_ping(best_ip, count=count, hz=hz, sim_key=code, job=job))
    return {"code": code, "name": NET_POP_NAMES.get(code, L(code)), "desc": pop["desc"], "home": pop["home"],
            "relay": best_ip, "stats": st, "answered": True}


def net_maxping_suggestion(best_home, neighbors):
    """best_home: summarize() of the best gru relay; neighbors: {code: summarize()}. -> dict or None."""
    if not best_home or best_home.get("p50") is None:
        return None
    p50, p95 = best_home["p50"], best_home.get("p95") or best_home["p50"]
    base = p50 + 30.0
    near = [(s.get("p50"), c) for c, s in (neighbors or {}).items() if s and s.get("p50") is not None]
    near.sort()
    value = base
    nearest = near[0] if near else None
    if nearest and base >= nearest[0] - 3:
        value = max(p95 + 10.0, nearest[0] - 5.0)
    value = int(clamp(int(math.ceil(value / 5.0) * 5), 25, 150))
    res = {"value": value, "home_p50": round(p50, 1), "nearest": None}
    if nearest:
        res["nearest"] = {"code": nearest[1], "p50": round(nearest[0], 1)}
        res["text"] = _bench_Lv("CS2: set Max Acceptable Matchmaking Ping (Settings > Game, or mm_dedicated_search_maxping %s in "
                                "the console) to %s to stay on São Paulo servers. Best São Paulo relay: %s ms; nearest other "
                                "region (%s): %s ms.",
                                "CS2: ajuste o ping máximo aceitável do matchmaking (Configurações > Jogo, ou "
                                "mm_dedicated_search_maxping %s no console) para %s e fique nos servidores de São Paulo. Melhor "
                                "relay de São Paulo: %s ms; região vizinha mais próxima (%s): %s ms.",
                                value, value, p50, NET_POP_NAMES.get(nearest[1], L(nearest[1])), float(nearest[0]))
    else:
        res["text"] = _bench_Lv("CS2: set Max Acceptable Matchmaking Ping (mm_dedicated_search_maxping %s) to %s. Best São Paulo "
                                "relay: %s ms.",
                                "CS2: ajuste o ping máximo aceitável do matchmaking (mm_dedicated_search_maxping %s) para %s. "
                                "Melhor relay de São Paulo: %s ms.", value, value, p50)
    return res


# ---------------------------------------------------------------------------
# Bufferbloat (latency under load)
# ---------------------------------------------------------------------------

class _NetLoad(object):
    def __init__(self, direction, streams=6, cap_bytes=15 * 10 ** 8, chunk_bytes=25 * 10 ** 6):
        self.direction, self.streams, self.cap, self.chunk = direction, streams, cap_bytes, chunk_bytes
        self.stop = threading.Event()
        self.bytes = 0
        self.lock = threading.Lock()
        self.errors = 0
        self.threads = []
        self.t0 = time.perf_counter()
        import ssl
        self.ctx = ssl.create_default_context()

    def _count(self, n):
        with self.lock:
            self.bytes += n
            if self.bytes >= self.cap:
                self.stop.set()

    def _down(self):
        while not self.stop.is_set():
            try:
                req = urllib.request.Request(NET_CF_DOWN % self.chunk, headers={"User-Agent": "VOLT/%s" % APP_VERSION})
                with urllib.request.urlopen(req, timeout=10, context=self.ctx) as r:
                    while not self.stop.is_set():
                        b = r.read(65536)
                        if not b:
                            break
                        self._count(len(b))
            except Exception:
                self.errors += 1
                time.sleep(0.2)

    def _up(self):
        block = os.urandom(65536)
        load = self

        class Body(object):
            def __init__(self, total):
                self.left = total

            def read(self, n=-1):
                if load.stop.is_set() or self.left <= 0:
                    return b""
                k = min(len(block), self.left)
                self.left -= k
                load._count(k)
                return block[:k]

        while not self.stop.is_set():
            try:
                req = urllib.request.Request(NET_CF_UP, data=Body(self.chunk), method="POST",
                                             headers={"Content-Type": "application/octet-stream",
                                                      "Content-Length": str(self.chunk), "User-Agent": "VOLT/%s" % APP_VERSION})
                with urllib.request.urlopen(req, timeout=15, context=self.ctx) as r:
                    r.read()
            except Exception:
                self.errors += 1
                time.sleep(0.2)

    def start(self):
        fn = self._down if self.direction == "down" else self._up
        self.t0 = time.perf_counter()
        for _ in range(self.streams):
            th = threading.Thread(target=fn, daemon=True, name="volt-net-" + self.direction)
            th.start()
            self.threads.append(th)

    def finish(self):
        self.stop.set()
        dt = max(1e-6, time.perf_counter() - self.t0)
        return {"mbps": round(self.bytes * 8 / dt / 1e6, 1), "bytes": self.bytes, "errors": self.errors}


def net_bufferbloat(probe_fn, idle_s=8, load_s=12, hz=10, streams=6, job=None, pct=(60, 95)):
    phases = {}
    idle = []
    job_progress(job, pct[0], L("Bufferbloat: idle latency", "Bufferbloat: latência parada"))
    net_probe_loop(probe_fn, hz, idle_s, idle, job=job)
    phases["idle"] = net_summarize(idle)
    for i, direction in enumerate(("down", "up")):
        if job_cancelled(job):
            break
        job_progress(job, pct[0] + (pct[1] - pct[0]) * (i + 1) / 3.0,
                     L("Bufferbloat: latency while downloading", "Bufferbloat: latência baixando dados") if direction == "down"
                     else L("Bufferbloat: latency while uploading", "Bufferbloat: latência enviando dados"))
        ld = _NetLoad(direction, streams=streams)
        ld.start()
        time.sleep(1.5)
        samples = []
        net_probe_loop(probe_fn, hz, load_s, samples, stop=ld.stop, job=job)
        capped = ld.stop.is_set()
        thr = ld.finish()
        st = net_summarize(samples)
        got = [x for x in samples if x is not None]
        if len(got) < max(10, int(hz * load_s * 0.5)) or thr["bytes"] < 10 ** 6:
            phases[direction] = {"latency": st, "throughput": thr, "grade": None, "incomplete": True,
                                 "reason": "data cap reached early" if capped else "load did not run (errors=%d)" % thr["errors"]}
        else:
            base = phases["idle"].get("p50") or 0.0
            added50 = st["p50"] - base
            phases[direction] = {"latency": st, "throughput": thr, "added_p50_ms": round(added50, 1),
                                 "added_p95_ms": round(st["p95"] - base, 1), "grade": net_grade(added50), "incomplete": False}
        time.sleep(2.0)
    grades = [phases[d]["grade"] for d in ("down", "up") if d in phases and phases[d].get("grade")]
    order = ["A+", "A", "B", "C", "D", "F"]
    phases["grade"] = max(grades, key=order.index) if grades else None
    return phases


def _net_demo_bufferbloat():
    idle = net_summarize([_net_simulated("gru")() for _ in range(80)])
    down = net_summarize([round(4.1 + 16 + random.Random(i).gauss(0, 3), 3) for i in range(120)])
    up = net_summarize([round(4.1 + 44 + random.Random(i + 7).gauss(0, 6), 3) for i in range(120)])
    res = {"idle": idle}
    for d, st, mbps in (("down", down, 482.6), ("up", up, 238.9)):
        a50 = st["p50"] - idle["p50"]
        res[d] = {"latency": st, "throughput": {"mbps": mbps, "bytes": int(mbps * 1.5e6), "errors": 0},
                  "added_p50_ms": round(a50, 1), "added_p95_ms": round(st["p95"] - idle["p50"], 1),
                  "grade": net_grade(a50), "incomplete": False}
    order = ["A+", "A", "B", "C", "D", "F"]
    res["grade"] = max([res["down"]["grade"], res["up"]["grade"]], key=order.index)
    return res


# ---------------------------------------------------------------------------
# Full test
# ---------------------------------------------------------------------------

def net_test(job, appid=730, bufferbloat=True, count=50, hz=10):
    appid = int(appid) if int(appid or 0) in NET_APPS else 730
    count = int(clamp(safe_int(count, 50) or 50, 10, 300))
    hz = float(clamp(safe_float(hz, 10) or 10, 1, 20))
    simulated = bool(DEMO or not IS_WIN)
    t0 = time.time()
    res = {"when": now_iso(), "appid": appid, "game": NET_APPS[appid], "simulated": simulated, "findings": []}
    job_progress(job, 2, L("Finding the router (gateway)", "Encontrando o roteador (gateway)"))
    gw = None
    try:
        gw = gateway_ip()
    except Exception:
        gw = None
    if simulated and not gw:
        gw = "192.168.1.1"
    if gw:
        res["gateway"] = {"ip": gw, "stats": net_summarize(_net_ping(gw, count=count, hz=hz, sim_key="gateway", job=job))}
    else:
        res["gateway"] = None
    job_progress(job, 15, _bench_Lv("Downloading Valve's relay list (%s)", "Baixando a lista de relays da Valve (%s)", NET_APPS[appid]))
    sdr, src = net_sdr_config(appid)
    res["sdr_source"] = src
    pops = net_pick_pops(sdr) if sdr else {}
    res["pops"] = []
    if pops:
        job_progress(job, 22, L("Pinging Valve relays (São Paulo and neighbors)", "Pingando relays da Valve (São Paulo e vizinhos)"))
        results = {}
        ths = []
        for code, pop in pops.items():
            def work(c=code, p=pop):
                try:
                    results[c] = _net_pop_measure(c, p, count, hz, job)
                except Exception:
                    log_exc("net: pop %s" % c)
            th = threading.Thread(target=work, daemon=True)
            th.start()
            ths.append(th)
        for th in ths:
            th.join(count / hz * 3 + 30)
        for code in NET_POP_CODES:
            if code in results:
                res["pops"].append(results[code])
    else:
        res["findings"].append(L("Could not get Valve's relay list (no internet or Steam API down), so game relays were not tested.",
                                 "Não consegui a lista de relays da Valve (sem internet ou API da Steam fora), então os relays do jogo não foram testados."))
    home = next((p for p in res["pops"] if p["code"] == "gru" and p.get("stats")), None)
    neighbors = {p["code"]: p["stats"] for p in res["pops"] if p["code"] != "gru" and p.get("stats")}
    res["maxping"] = net_maxping_suggestion(home["stats"], neighbors) if (home and appid == 730) else None
    if res["pops"] and not any(p.get("answered") for p in res["pops"]):
        res["findings"].append(L("Valve relays did not answer ping (ICMP may be filtered on the way). This does not mean the game is bad.",
                                 "Os relays da Valve não responderam ao ping (o ICMP pode estar filtrado no caminho). Isso não quer dizer que o jogo está ruim."))
    if bufferbloat and not job_cancelled(job):
        if simulated:
            res["bufferbloat"] = _net_demo_bufferbloat()
        else:
            target = (home or {}).get("relay") or "1.1.1.1"
            fn, close = _net_probe_fn(target)
            try:
                res["bufferbloat"] = net_bufferbloat(fn, hz=hz, job=job, pct=(55, 95))
                res["bufferbloat"]["target"] = target
            except Exception:
                log_exc("net: bufferbloat")
                res["bufferbloat"] = {"error": L("Bufferbloat test failed.", "O teste de bufferbloat falhou.")}
            finally:
                close()
    else:
        res["bufferbloat"] = None
    _net_findings(res)
    res["took_s"] = round(time.time() - t0, 1)
    try:
        write_json(NET_LAST_FILE, res)
        append_jsonl(NET_HISTORY_FILE, {k: res.get(k) for k in ("when", "appid", "simulated", "gateway", "maxping", "took_s")})
    except Exception:
        log_exc("net: save")
    job_progress(job, 100, L("Network test done", "Teste de rede concluído"))
    return res


def _net_findings(res):
    f = res["findings"]
    g = (res.get("gateway") or {}).get("stats") or {}
    if g.get("p99") is not None and g["p99"] > 5:
        f.append(_bench_Lv("The router itself is slow to answer (p99 %s ms on a wired link): the problem is inside the house "
                           "(cable, router or PC), not the internet.",
                           "O próprio roteador demora para responder (p99 de %s ms no cabo): o problema está dentro de casa "
                           "(cabo, roteador ou PC), não na internet.", float(g["p99"])))
    for p in res.get("pops") or []:
        st = p.get("stats") or {}
        ci = st.get("loss_ci95") or [0, 0]
        if st.get("lost"):
            f.append(_bench_Lv("Packet loss to %s: %s of %s (95%% range %s to %s%%).",
                               "Perda de pacotes para %s: %s de %s (faixa de 95%% de %s a %s%%).",
                               p["name"], st["lost"], st["n"], float(ci[0]), float(ci[1])))
    home = next((p for p in res.get("pops") or [] if p["code"] == "gru" and p.get("stats")), None)
    if home and home["stats"].get("p50") is not None:
        f.append(_bench_Lv("Best São Paulo relay: %s ms (jitter %s ms).", "Melhor relay de São Paulo: %s ms (jitter de %s ms).",
                           float(home["stats"]["p50"]), (home["stats"].get("jitter_ms") or 0.0, 2)))
    bb = res.get("bufferbloat") or {}
    if bb.get("grade"):
        worst = max((d for d in ("down", "up") if (bb.get(d) or {}).get("grade")),
                    key=lambda d: ["A+", "A", "B", "C", "D", "F"].index(bb[d]["grade"]), default=None)
        if worst and bb["grade"] in ("C", "D", "F"):
            f.append(_bench_Lv("Bufferbloat grade %s: latency rises %s ms when the connection is busy (%s). Enable SQM / "
                               "Smart Queue in the router, or limit downloads while gaming.",
                               "Nota de bufferbloat %s: a latência sobe %s ms quando a conexão está ocupada (%s). Ative SQM / "
                               "Smart Queue no roteador, ou limite downloads enquanto joga.", bb["grade"],
                               float(bb[worst]["added_p50_ms"]), L("download", "download") if worst == "down" else L("upload", "upload")))
        else:
            f.append(_bench_Lv("Bufferbloat grade %s: latency stays low under load.", "Nota de bufferbloat %s: a latência fica baixa com a conexão ocupada.",
                               bb["grade"]))
    if res.get("maxping"):
        f.append(res["maxping"]["text"])


def net_last():
    return read_json(NET_LAST_FILE, None)


def net_history(limit=30):
    return read_jsonl(NET_HISTORY_FILE)[-limit:]


@route("POST", "/api/net/test")
def net_api_test(req):
    b = getattr(req, "body", None) or {}
    appid = safe_int(b.get("appid"), 730) or 730
    bb = b.get("bufferbloat")
    bb = True if bb is None else bool(bb)
    j = job_submit("net_test", L("Network test", "Teste de rede"), net_test, appid, bb, safe_int(b.get("count"), 50) or 50)
    return j


@route("GET", "/api/net/last")
def net_api_last(req):
    return {"last": net_last(), "history": net_history()}


